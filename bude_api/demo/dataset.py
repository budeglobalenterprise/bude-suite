"""Load the written demo content in `demo/data/*.json` for all four apps.

The files hold day offsets (0 = today, -3 = three days ago), never dates, so
the same content is always current. Records belong to both demo logins: the
public read-only one and the demo manager.

    bench --site <site> execute bude_api.demo.dataset.run \
      --kwargs "{'confirm_demo_data': True}"

`refresh` removes the previous load and loads again; schedule it weekly to
keep "today" and "overdue" meaningful. `cleanup.run(run_id)` only removes.
Run persona.py and app_data.py first: this builds on their items and people.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

try:
    import frappe
except ImportError:  # pragma: no cover
    frappe = None

from .config import demo_runs_root, make_run_id, require_write_guard
from .hr_seed import HrDemoSeeder
from .persona import EMAIL as MANAGER_USER, ROLES as MANAGER_ROLES
from .public_demo_user import DEMO_ROLES, DEMO_USER

DATA = Path(__file__).with_name("data")
FILES = ("inventory", "hr", "sales", "helpdesk")
TEAM = {"EMP-01": "Arun", "EMP-02": "Divya", "EMP-03": "Farhan"}  # made by persona.py
RESOLVE_HOURS = {"Urgent": 8, "High": 24, "Medium": 48, "Low": 72}


def load_files() -> dict:
    return {f: json.loads((DATA / f"{f}.json").read_text(encoding="utf-8")) for f in FILES}


def stock_shortfalls(data: dict) -> dict[str, float]:
    """Extra opening stock each item needs so Stores never goes negative.

    Replays the same dated movements the loader posts. Items from app_data.py
    start at zero here: whatever the site already holds is left out of it.
    """
    inv, sales = data["inventory"], data["sales"]
    events = [(-10_000, 0, i["item_code"], i["opening_qty"]) for i in inv["items"]]
    for m in inv["stock_moves"]:
        if m["to_warehouse"] == "Stores":
            events.append((m["day"], 0, m["item_code"], m["qty"]))
        if m["from_warehouse"] == "Stores":
            events.append((m["day"], 1, m["item_code"], -m["qty"]))
    for order in sales["sales_orders"]:
        for line in order["lines"]:
            qty = delivered_qty(line["qty"], order["delivered_percent"])
            events.append((delivery_day(order), 1, line["item_code"], -qty))
    for count in inv["stock_counts"]:
        if count["warehouse"] == "Stores":
            for line in count["lines"]:
                lost = min(0, line["counted_qty"] - line["system_qty"])
                events.append((count["day"], 1, line["item_code"], lost))
    balance, lowest = Counter(), Counter()
    for _day, _kind, code, qty in sorted(events):
        balance[code] += qty
        lowest[code] = min(lowest[code], balance[code])
    return {code: -low for code, low in lowest.items() if low < 0}


def delivered_qty(qty: float, percent: float) -> int:
    return round(qty * percent / 100)


def delivery_day(order: dict) -> int:
    return max(order["order_day"], min(order["delivery_day"], -1))


def run(run_id: str | None = None, confirm_demo_data: bool = False) -> dict:
    tag = run_id or make_run_id("dataset")
    require_write_guard(run_id=tag, site=getattr(getattr(frappe, "local", None), "site", None),
                        confirm_demo_data=confirm_demo_data)
    data = load_files()
    first = data["sales"]["customers"][0]["name"]
    if frappe.db.exists("Customer", first):
        raise RuntimeError(f"This data is already loaded ({first} exists). Use dataset.refresh.")
    seeder = DatasetSeeder(tag, data)
    # mute_emails only holds in this process: the mail worker still sends what
    # is queued here. So queue nothing.
    with patch.object(frappe, "sendmail"):
        manifest = seeder.seed_all()
    return {"run_id": tag, "records": {k: v["count"] for k, v in manifest["records"].items()},
            "warnings": manifest["warnings"]}


def refresh(confirm_demo_data: bool = False) -> dict:
    """Replace the last load with a fresh one, dated from today."""
    from . import cleanup

    for path in sorted(demo_runs_root().glob("*-dataset/manifest.json"), reverse=True):
        if not (path.parent / "cleanup-report.json").exists():
            cleanup.run(path.parent.name, confirm_demo_data=confirm_demo_data)
    return run(confirm_demo_data=confirm_demo_data)


class DatasetSeeder(HrDemoSeeder):
    def __init__(self, run_id: str, data: dict) -> None:
        super().__init__(run_id, employee=frappe.db.get_value("Employee", {"user_id": DEMO_USER}))
        self.manifest["kind"] = "dataset"
        self.inv, self.hr = data["inventory"], data["hr"]
        self.sales, self.desk = data["sales"], data["helpdesk"]
        self.short = stock_shortfalls(data)
        self.now = datetime.now().replace(microsecond=0)
        self.today = self.now.date()
        self.ids: dict[str, str] = {}  # dataset id -> document name

    # -- orchestration ---------------------------------------------------- #
    def seed_all(self) -> dict:
        if not self._employee_arg or not self._resolve_employee():
            raise RuntimeError(f"No Employee is linked to {DEMO_USER}.")
        self.company = self.employee["company"]
        self.abbr = frappe.db.get_value("Company", self.company, "abbr")
        manager = frappe.db.get_value("Employee", {"user_id": MANAGER_USER})
        if not manager:
            raise RuntimeError("Run bude_api.demo.persona first.")
        self.people = {"DEMO": self.employee["name"], "MANAGER": manager}
        frappe.flags.mute_emails = True  # example.com addresses are not real inboxes
        for step in (
            self._settings, self._safe_phones, self._roles, self._employees, self._leave_years,
            # Leave first: ERPNext refuses it on a day already marked present.
            self._seed_masters, self._seed_leave, self._seed_attendance, self._seed_checkins,
            self._seed_expense_claims, self._seed_advances, self._seed_travel_requests,
            self._seed_grievance, self._seed_timesheets, self._seed_payroll,
            self._team_attendance, self._profiles, self._appraisals, self._training,
            self._onboarding, self._promotions, self._documents, self._requests,
            self._approvals, self._notifications,
            self._items, self._suppliers, self._customers, self._opening_stock,
            self._quotations, self._sales_orders, self._stock_timeline, self._quality,
            self._invoices, self._returns, self._exceptions, self._assets,
            self._leads, self._deals, self._activities, self._tasks, self._visits, self._claims,
            self._tickets, self._articles, self._site_visits,
        ):
            # A savepoint per step: a failed step must not undo the others.
            frappe.db.savepoint("dataset_step")
            before = len(self.manifest.get("order", []))
            try:
                step()
                self._commit()
            except Exception as exc:  # pragma: no cover - depends on site state
                self._warn(f"{step.__name__} failed: {type(exc).__name__}: {exc}")
                frappe.db.rollback(save_point="dataset_step")
                self._forget(before)
            self.write_manifest(self.manifest)  # a crash must still be removable
        return self.manifest

    def _forget(self, keep: int) -> None:
        for doctype, name in self.manifest.get("order", [])[keep:]:
            entry = self.manifest["records"][doctype]
            entry["names"].remove(name)
            entry["count"] = len(entry["names"])
        self.manifest["order"] = self.manifest.get("order", [])[:keep]

    # -- helpers ---------------------------------------------------------- #
    def _day(self, offset: int) -> date:
        return self.today + timedelta(days=offset)

    def _at(self, offset: int, hour: int = 10, minute: int = 0) -> datetime:
        """A time on that day; never later than now for a past or current day."""
        when = datetime.combine(self._day(offset), datetime.min.time()).replace(
            hour=hour, minute=minute)
        return min(when, self.now - timedelta(minutes=5)) if offset <= 0 else when

    def _user(self, person: str | None) -> str | None:
        """Only two people have logins; their colleagues' records go to the manager."""
        return None if person is None else DEMO_USER if person == "DEMO" else MANAGER_USER

    def _wh(self, name: str) -> str:
        return f"{name} - {self.abbr}"

    def _stamp(self, doctype: str, name: str | None, person: str | None = None,
               when: datetime | None = None, **values) -> None:
        if not name:
            return
        if person:
            values["owner"] = self._user(person)
        if when:
            values.update(creation=when, modified=when)
        if values:
            frappe.db.set_value(doctype, name, values, update_modified=False)

    def _add(self, key: str | None, payload: dict, submit: bool = False, person: str | None = None,
             when: datetime | None = None) -> str | None:
        name = self._insert(payload, submit=submit)
        if name:
            self._stamp(payload["doctype"], name, person, when)
            if key:
                self.ids[key] = name
        return name

    def _ensure(self, doctype: str, name: str, payload: dict) -> str | None:
        return name if frappe.db.exists(doctype, name) else self._insert(
            {"doctype": doctype, **payload})

    def _submit_doc(self, key: str | None, doc, person: str | None = None,
                    when: datetime | None = None) -> str | None:
        """Submit a document ERPNext's own mapper built (delivery, payment, ...)."""
        savepoint = f"demo_{self._savepoint_seq}"
        self._savepoint_seq += 1
        frappe.db.savepoint(savepoint)
        try:
            doc.flags.ignore_permissions = True
            doc.insert(ignore_permissions=True)
            doc.submit()
        except Exception as exc:
            self._warn(f"Could not create {doc.doctype} {key or ''}: {exc}")
            frappe.db.rollback(save_point=savepoint)
            return None
        self._record(doc.doctype, doc.name)
        self._stamp(doc.doctype, doc.name, person, when)
        if key:
            self.ids[key] = doc.name
        return doc.name

    def _posted(self, day: int, hour: int = 11) -> dict:
        when = self._at(day, hour)
        return {"set_posting_time": 1, "posting_date": str(when.date()),
                "posting_time": str(when.time())}

    def _settings(self) -> None:
        field = "enable_serial_and_batch_no_for_item"
        if frappe.get_meta("Stock Settings").has_field(field) and not frappe.db.get_single_value(
                "Stock Settings", field):
            frappe.db.set_single_value("Stock Settings", field, 1)
            self._warn("Turned on Stock Settings > Activate Serial and Batch No for Item; "
                       "cleanup leaves it on.")

    # -- people ----------------------------------------------------------- #
    def _safe_phones(self) -> None:
        """Earlier runs used number ranges that can belong to real people."""
        for doctype, field, prefix, extra in (
            ("Employee", "cell_number", "+91 98400 1", {"name": ["like", "HR-EMP-DEMO-%"]}),
            ("Lead", "mobile_no", "+91 94430 2", {"email_id": ["like", "%.example.com"]}),
        ):
            for row in frappe.get_all(doctype, fields=["name", field],
                                      filters={field: ["like", f"{prefix}%"], **extra}):
                frappe.db.set_value(doctype, row.name, field,
                                    f"+91 00000 0{row[field][-4:]}", update_modified=False)

    def _roles(self) -> None:
        for user, roles in ((DEMO_USER, DEMO_ROLES), (MANAGER_USER, MANAGER_ROLES)):
            have = set(frappe.get_roles(user))
            missing = [r for r in roles if r not in have and frappe.db.exists("Role", r)]
            if missing:
                frappe.get_doc("User", user).add_roles(*missing)
        if frappe.db.exists("DocType", "HD Agent") and not frappe.db.exists("HD Agent", DEMO_USER):
            self._insert({"doctype": "HD Agent", "user": DEMO_USER, "agent_name": "Public Demo",
                          "is_active": 1})

    def _employees(self) -> None:
        for key, first in TEAM.items():
            self.people[key] = frappe.db.get_value(
                "Employee", {"name": ["like", "HR-EMP-DEMO-%"], "first_name": first})
        for i, e in enumerate(self.hr["employees"], start=11):
            self._ensure("Designation", e["designation"], {"designation_name": e["designation"]})
            dept = f"{e['department']} - {self.abbr}"
            approver = self._user(e["reports_to"])
            self.people[e["id"]] = self._insert({
                "doctype": "Employee", "__set_name": f"HR-EMP-DEMO-{i}",
                "first_name": e["first_name"], "last_name": e["last_name"],
                "gender": frappe.db.get_value("Gender", {}, "name"), "date_of_birth": "1993-04-12",
                "date_of_joining": str(self._day(e["joined_day"])), "company": self.company,
                "status": "Active", "department": dept if frappe.db.exists("Department", dept) else None,
                "designation": e["designation"], "reports_to": self.people[e["reports_to"]],
                "leave_approver": approver, "expense_approver": approver,
                "shift_request_approver": approver, "cell_number": e["phone"],
                "company_email": e["email"], "holiday_list": self.employee.get("holiday_list"),
            })
        self.people = {k: v for k, v in self.people.items() if v}

    def _leave_years(self) -> None:
        """Holidays and leave balances for every year the data touches: late in
        December, next month's leave needs next year's list and allocation."""
        for year in sorted({self.today.year, self._day(45).year}):
            first, last = date(year, 1, 1), date(year, 12, 31)
            title = f"{self.company} Holidays {year}"
            days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
            self._ensure("Holiday List", title, {
                "holiday_list_name": title, "from_date": str(first), "to_date": str(last),
                "holidays": [{"holiday_date": str(d), "description": "Sunday"}
                             for d in days if d.weekday() == 6]})
            for emp in self.people.values():
                joined = frappe.db.get_value("Employee", emp, "date_of_joining")
                start = max(first, joined)
                if frappe.db.exists("DocType", "Holiday List Assignment") and not frappe.db.exists(
                    "Holiday List Assignment",
                    {"assigned_to": emp, "from_date": ["between", [first, last]], "docstatus": 1},
                ):
                    self._insert({"doctype": "Holiday List Assignment", "applicable_for": "Employee",
                                  "assigned_to": emp, "holiday_list": title,
                                  "from_date": str(start)}, submit=True)
                for leave_type, count in (("Casual Leave", 12), ("Sick Leave", 8),
                                          ("Privilege Leave", 15)):
                    if not frappe.db.exists("Leave Allocation", {
                            "employee": emp, "leave_type": leave_type, "docstatus": 1,
                            "to_date": [">=", start], "from_date": ["<=", last]}):
                        self._insert({"doctype": "Leave Allocation", "employee": emp,
                                      "leave_type": leave_type, "from_date": str(start),
                                      "to_date": str(last),
                                      # A recent joiner gets a share, not a full year.
                                      "new_leaves_allocated": max(
                                          1, round(count * ((last - start).days + 1) / 365))},
                                     submit=True)

    def _leave(self, emp: str, leave_type: str, offset: int, days: int, status: str,
               reason: str, approver: str) -> None:
        start = self._day(offset)
        if start.weekday() == 6:
            start += timedelta(days=1)
        end = start + timedelta(days=days - 1)
        if end.year != start.year:  # ERPNext refuses leave across two allocations
            start, end = date(end.year, 1, 2), date(end.year, 1, 1 + days)
        self._insert({"doctype": "Leave Application", "employee": emp, "leave_type": leave_type,
                      "from_date": str(start), "to_date": str(end), "description": reason,
                      "status": status, "company": self.company, "leave_approver": approver},
                     submit=status == "Approved")

    def _seed_leave(self) -> None:
        me, boss = self.employee["name"], self._approver("leave_approver")
        self._leave(me, "Sick Leave", -24, 1, "Approved", "Fever", boss)
        self._leave(me, "Casual Leave", -39, 2, "Approved", "Family function", boss)
        self._leave(me, "Casual Leave", 12, 2, "Open", "Personal errand", boss)

    def _team_attendance(self) -> None:
        """Two working weeks for everyone else, so Today and Team are never blank."""
        others = [(k, e) for k, e in self.people.items() if k != "DEMO"]
        for n, (_key, emp) in enumerate(others):
            joined = frappe.db.get_value("Employee", emp, "date_of_joining")
            for back in range(15):
                day = self._day(-back)
                if day.weekday() == 6 or day < joined or frappe.db.exists(
                        "Attendance", {"employee": emp, "attendance_date": str(day),
                                       "docstatus": ["<", 2]}):
                    continue
                absent = (n * 5 + back) % 23 == 7
                self._insert({"doctype": "Attendance", "employee": emp, "company": self.company,
                              "attendance_date": str(day), "status": "Absent" if absent else "Present",
                              "late_entry": int(not absent and (n * 3 + back) % 9 == 2),
                              "working_hours": 0 if absent else 8}, submit=True)

    def _profiles(self) -> None:
        for p in self.hr["profiles"]:
            emp = self.people.get(p["employee"])
            if not emp:
                continue
            doc = frappe.get_doc("Employee", emp)
            if not doc.get("education"):
                for e in p["education"]:
                    doc.append("education", {"school_univ": e["school"],
                                             "qualification": e["qualification"],
                                             "year_of_passing": self.today.year + e["year_offset"]})
                for j in p["past_jobs"]:
                    doc.append("external_work_history", {
                        "company_name": j["company"], "designation": j["designation"],
                        "total_experience": f"{j['years']} years"})
                contact = p["emergency_contact"]
                doc.update({"person_to_be_contacted": contact["name"],
                            "relation": contact["relation"],
                            "emergency_phone_number": contact["phone"]})
                doc.flags.ignore_mandatory = True
                doc.save(ignore_permissions=True)
            for s in p["skills"]:
                self._ensure("Skill", s["skill"], {"skill_name": s["skill"]})
            if not frappe.db.exists("Employee Skill Map", emp):
                self._insert({"doctype": "Employee Skill Map", "employee": emp, "employee_skills": [
                    {"skill": s["skill"], "proficiency": s["rating_1_to_5"] / 5,
                     "evaluation_date": str(self._day(-30))} for s in p["skills"]]})

    def _appraisals(self) -> None:
        for a in self.hr["appraisals"]:
            start, end = self._day(a["start_day"]), self._day(a["end_day"])
            cycle = f"{self.company} review {start:%b %Y} to {end:%b %Y}"
            self._ensure("Appraisal Cycle", cycle, {
                "cycle_name": cycle, "company": self.company, "start_date": str(start),
                "end_date": str(end), "kra_evaluation_method": "Manual Rating"})
            self._add(a["id"], {
                "doctype": "Appraisal", "employee": self.people.get(a["employee"]),
                "company": self.company, "appraisal_cycle": cycle, "start_date": str(start),
                "end_date": str(end), "rate_goals_manually": 1, "remarks": a["feedback"],
                "goals": [{"kra": g["goal"], "per_weightage": g["weight_percent"],
                           "score": g["score_1_to_5"]} for g in a["goals"]]})

    def _training(self) -> None:
        for t in self.hr["training_events"]:
            start = datetime.combine(self._day(t["start_day"]), datetime.min.time()).replace(hour=10)
            done = t["start_day"] < 0
            event = self._add(t["id"], {
                "doctype": "Training Event", "event_name": t["name"], "type": t["type"],
                "event_status": "Completed" if done else "Scheduled", "company": self.company,
                "trainer_name": t["trainer"], "location": t["location"], "start_time": str(start),
                "end_time": str(start + timedelta(hours=t["hours"])), "introduction": t["summary"],
                "employees": [{"employee": self.people[p],
                               "status": "Completed" if done else "Open",
                               "attendance": "Present" if done else None}
                              for p in t["attendees"] if p in self.people]}, submit=True)
            for person in t["attendees"] if event and done else ():
                if frappe.db.exists("Employee Skill Map", self.people.get(person)):
                    record = frappe.get_doc("Employee Skill Map", self.people[person])
                    record.append("trainings", {"training": event, "training_date": start.date()})
                    record.save(ignore_permissions=True)

    def _onboarding(self) -> None:
        """Left as drafts: submitting one creates a project and emails tasks."""
        for o in self.hr["onboarding"]:
            emp = frappe.get_doc("Employee", self.people[o["employee"]])
            applicant = self._insert({
                "doctype": "Job Applicant", "applicant_name": emp.employee_name,
                "email_id": emp.company_email, "status": "Accepted", "designation": emp.designation})
            offer = applicant and self._insert({
                "doctype": "Job Offer", "job_applicant": applicant, "status": "Accepted",
                "applicant_name": emp.employee_name, "designation": emp.designation,
                "offer_date": str(emp.date_of_joining - timedelta(days=14)), "company": self.company})
            if offer:
                self._add(o["id"], {
                    "doctype": "Employee Onboarding", "job_applicant": applicant, "job_offer": offer,
                    "employee": emp.name, "employee_name": emp.employee_name,
                    "company": self.company, "date_of_joining": str(emp.date_of_joining),
                    "boarding_begins_on": str(emp.date_of_joining), "boarding_status": "In Process",
                    "activities": [{"activity_name": a["task"], "user": MANAGER_USER}
                                   for a in o["activities"]]})

    def _promotions(self) -> None:
        for p in self.hr["promotions"]:
            emp = self.people.get(p["employee"])
            self._ensure("Designation", p["to_designation"], {"designation_name": p["to_designation"]})
            # The title held now, not the written one: cancelling puts it back.
            title = frappe.db.get_value("Employee", emp, "designation")
            self._add(p["id"], {
                "doctype": "Employee Promotion", "employee": emp, "company": self.company,
                "promotion_date": str(self._day(p["day"])),
                "promotion_details": [{"property": "Designation", "fieldname": "designation",
                                       "current": title,
                                       "new": p["to_designation"]}]}, submit=True)

    def _documents(self) -> None:
        for d in self.hr["documents"]:
            self._add(d["id"], {
                "doctype": "File", "file_name": f"{d['title']}.txt", "is_private": 1,
                "attached_to_doctype": "Employee", "attached_to_name": self.people[d["employee"]],
                "content": f"{self.company}\n{d['title']} ({d['kind']})\n\n{d['body']}\n"},
                person=d["employee"])

    def _requests(self) -> None:
        for r in self.hr["requests"]:
            self._add(r["id"], {
                "doctype": "ToDo", "allocated_to": self._user(r["employee"]),
                "reference_type": "Employee", "reference_name": self.people[r["employee"]],
                "description": f"{r['subject']}\n{r['details']}", "status": r["status"],
                "date": str(self._day(r["day"] + 7))}, person=r["employee"], when=self._at(r["day"]))

    def _approvals(self) -> None:
        shift = frappe.db.exists("Shift Type", "General Shift")
        me = self.employee["name"]
        if shift and not frappe.db.exists("Shift Assignment", {
                "employee": me, "docstatus": 1, "end_date": ["is", "not set"]}):
            self._insert({"doctype": "Shift Assignment", "employee": me, "shift_type": shift,
                          "company": self.company, "status": "Active",
                          "start_date": str(self._day(-30))}, submit=True)
            self._insert({"doctype": "Shift Request", "employee": me, "shift_type": shift,
                          "company": self.company, "status": "Draft", "approver": MANAGER_USER,
                          "from_date": str(self._day(-45)), "to_date": str(self._day(-44))})
        for a in self.hr["team_approvals"]:
            emp, approver = self.people.get(a["employee"]), self._user(a["approver"])
            day = self._day(a["start_day"])
            if a["kind"] == "leave":
                self._leave(emp, "Casual Leave", a["start_day"], a["days"], "Open", a["reason"], approver)
            elif a["kind"] == "shift" and shift:
                self._insert({"doctype": "Shift Request", "employee": emp, "company": self.company,
                              "shift_type": shift, "from_date": str(day), "status": "Draft",
                              "to_date": str(day + timedelta(days=a["days"] - 1)),
                              "approver": approver})
            elif a["kind"] == "expense":
                self._insert({
                    "doctype": "Expense Claim", "employee": emp, "company": self.company,
                    "posting_date": str(day), "expense_approver": approver,
                    "currency": self._currency(), "exchange_rate": 1,
                    "payable_account": self._payable_account(), "approval_status": "Draft",
                    "expenses": [{"expense_date": str(day), "expense_type": "Others",
                                  "description": a["reason"], "amount": a["amount"],
                                  "sanctioned_amount": a["amount"],
                                  "default_account": self._expense_account(),
                                  "cost_center": self._cost_center()}]})

    def _notifications(self) -> None:
        for n in self.hr["notifications"]:
            self._add(n["id"], {
                "doctype": "Notification Log", "for_user": self._user(n["for"]), "type": "Alert",
                "subject": n["subject"], "document_type": n["about"], "read": int(n["read"]),
                "from_user": "Administrator"}, when=self._at(n["day"], 9))

    # -- inventory -------------------------------------------------------- #
    def _items(self) -> None:
        for i in self.inv["items"]:
            self._ensure("Item Group", i["item_group"], {
                "item_group_name": i["item_group"], "parent_item_group": "All Item Groups"})
            self._ensure("UOM", i["uom"], {"uom_name": i["uom"]})
            code, tracking = i["item_code"], i["tracking"]
            self._insert({
                "doctype": "Item", "item_code": code, "item_name": i["item_name"],
                "item_group": i["item_group"], "stock_uom": i["uom"], "is_stock_item": 1,
                "description": i["description"], "valuation_rate": i["buying_rate"],
                "standard_rate": i["selling_rate"], "allow_alternative_item": 1,
                "has_batch_no": int(tracking == "batch"), "create_new_batch": int(tracking == "batch"),
                "batch_number_series": f"{code}-B.###" if tracking == "batch" else None,
                "has_expiry_date": int(tracking == "batch"),
                "shelf_life_in_days": 365 if tracking == "batch" else None,
                "has_serial_no": int(tracking == "serial"),
                "serial_no_series": f"{code}-.####" if tracking == "serial" else None,
                "barcodes": [{"barcode": f"89012350{code[-4:]}{len(code)}"}],
                "item_defaults": [{"company": self.company, "default_warehouse": self._wh("Stores")}],
                "reorder_levels": [{"warehouse": self._wh("Stores"),
                                    "warehouse_reorder_level": i["reorder_level"],
                                    "warehouse_reorder_qty": i["reorder_level"] * 2,
                                    "material_request_type": "Purchase"}]})
        for a in self.inv["alternatives"]:
            frappe.db.set_value("Item", a["item_code"], "allow_alternative_item", 1)
            self._insert({"doctype": "Item Alternative", "item_code": a["item_code"],
                          "alternative_item_code": a["alternative_item_code"], "two_way": 1})

    def _suppliers(self) -> None:
        for s in self.inv["suppliers"]:
            self._add(s["id"], {"doctype": "Supplier", "supplier_name": s["name"],
                                "supplier_group": "Distributor", "__ignore_mandatory": True})
            self._contact("Supplier", self.ids.get(s["id"]), s["contact_name"], s["email"], s["phone"])

    def _contact(self, doctype, party, person, email, phone, title=None) -> str | None:
        first, _, last = person.partition(" ")
        return party and self._insert({
            "doctype": "Contact", "first_name": first, "last_name": last, "designation": title,
            "email_ids": [{"email_id": email, "is_primary": 1}],
            "phone_nos": [{"phone": phone, "is_primary_mobile_no": 1}],
            "links": [{"link_doctype": doctype, "link_name": party}]})

    def _opening_stock(self) -> None:
        """Everything starts in Stores, a day before the first movement."""
        batches, serials = defaultdict(list), defaultdict(list)
        extra = Counter(self.short)
        for b in sorted(self.inv["batches"], key=lambda b: b["expiry_day"]):
            if b["expiry_day"] < 0:
                extra[b["item_code"]] += b["qty"]  # ERPNext never picks an expired batch
            batches[b["item_code"]].append([b["batch_no"], b["qty"]])
            self._insert({"doctype": "Batch", "batch_id": b["batch_no"], "item": b["item_code"],
                          "manufacturing_date": str(self._day(b["made_day"])),
                          "expiry_date": str(self._day(b["expiry_day"]))})
        for s in self.inv["serials"]:
            serials[s["item_code"]].append(s["serial_no"])
        rows = []
        new = {i["item_code"]: i for i in self.inv["items"]}
        for code in [*new, *(c for c in self.short if c not in new)]:
            item = new.get(code)
            row = {"item_code": code, "t_warehouse": self._wh("Stores"),
                   "basic_rate": item["buying_rate"] if item
                   else frappe.db.get_value("Item", code, "valuation_rate")}
            if batches[code]:
                batches[code][-1][1] += extra[code]
                rows += [{**row, "qty": q, "batch_no": b, "use_serial_batch_fields": 1}
                         for b, q in batches[code]]
            elif serials[code]:
                names = serials[code] + [f"{code}-S{n + 1:02d}" for n in range(int(extra[code]))]
                rows.append({**row, "qty": len(names), "serial_no": "\n".join(names),
                             "use_serial_batch_fields": 1})
            else:
                rows.append({**row, "qty": extra[code] + (item["opening_qty"] if item else 0)})
        first = min(m["day"] for m in self.inv["stock_moves"]) - 1
        self._add("OPENING", {
            "doctype": "Stock Entry", "stock_entry_type": "Material Receipt",
            "company": self.company, "remarks": "Opening stock", "items": rows,
            **self._posted(first)}, submit=True, person="DEMO", when=self._at(first))
        for s in self.inv["serials"]:
            if frappe.db.exists("Serial No", s["serial_no"]):
                frappe.db.set_value("Serial No", s["serial_no"], "warranty_expiry_date",
                                    str(self._day(s["warranty_end_day"])))

    def _stock_timeline(self) -> None:
        """Receipts, moves, deliveries and counts in date order, as they happened."""
        events = [(m["day"], n, self._move, m) for m in self.inv["stock_moves"]
                  for n in [{"receipt": 0, "transfer": 1, "issue": 2}[m["type"]]]]
        events += [(p["order_day"], 0, self._purchase, p) for p in self.inv["purchase_orders"]]
        events += [(delivery_day(o), 3, self._delivery, o) for o in self.sales["sales_orders"]
                   if o["delivered_percent"]]
        events += [(c["day"], 4, self._count, c) for c in self.inv["stock_counts"]]
        for _day, _rank, post, row in sorted(events, key=lambda e: e[:2]):
            post(row)

    def _move(self, m: dict) -> None:
        kind = {"receipt": "Material Receipt", "transfer": "Material Transfer",
                "issue": "Material Issue"}[m["type"]]
        rate = frappe.db.get_value("Item", m["item_code"], "valuation_rate")
        self._add(m["id"], {
            "doctype": "Stock Entry", "stock_entry_type": kind, "company": self.company,
            "remarks": m["remark"], **self._posted(m["day"], 12),
            "items": [{"item_code": m["item_code"], "qty": m["qty"],
                       "basic_rate": rate if kind == "Material Receipt" else None,
                       "s_warehouse": m["from_warehouse"] and self._wh(m["from_warehouse"]),
                       "t_warehouse": m["to_warehouse"] and self._wh(m["to_warehouse"])}],
        }, submit=True, person="DEMO", when=self._at(m["day"], 12))

    def _purchase(self, p: dict) -> None:
        due, dock = str(self._day(p["due_day"])), self._wh("Receiving Dock")
        name = self._add(p["id"], {
            "doctype": "Purchase Order", "supplier": self.ids.get(p["supplier"]),
            "company": self.company, "transaction_date": str(self._day(p["order_day"])),
            "schedule_date": due, "set_warehouse": dock,
            "items": [{"item_code": x["item_code"], "qty": x["qty"], "rate": x["rate"],
                       "schedule_date": due, "warehouse": dock} for x in p["lines"]],
        }, submit=True, person="MANAGER", when=self._at(p["order_day"]))
        if not name or not p["received_percent"]:
            return
        from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_receipt

        day = max(p["order_day"], min(p["due_day"], -1))
        doc = make_purchase_receipt(name)
        for row in doc.items:
            row.qty = row.received_qty = delivered_qty(row.qty, p["received_percent"])
        doc.items = [r for r in doc.items if r.qty]
        doc.update(self._posted(day, 12))
        self._submit_doc(f"{p['id']}-PR", doc, "DEMO", self._at(day, 12))

    def _delivery(self, o: dict) -> None:
        if o["id"] not in self.ids:
            return
        from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

        day = delivery_day(o)
        doc = make_delivery_note(self.ids[o["id"]])
        for row in doc.items:
            row.qty = delivered_qty(row.qty, o["delivered_percent"])
        doc.items = [r for r in doc.items if r.qty]
        doc.update(self._posted(day, 15))
        self._submit_doc(f"{o['id']}-DN", doc, o["owner"], self._at(day, 15))

    def _count(self, c: dict) -> None:
        """Keep the written difference; the expected figure is what the site holds."""
        from erpnext.stock.utils import get_stock_balance

        when, warehouse, rows = self._posted(c["day"], 17), self._wh(c["warehouse"]), []
        for x in c["lines"]:
            tracked = frappe.db.get_value("Item", x["item_code"], ["has_batch_no", "has_serial_no"])
            held = get_stock_balance(x["item_code"], warehouse, when["posting_date"],
                                     when["posting_time"])
            if any(tracked) or held <= 0:
                continue  # tracked stock is counted per batch or serial, not as one figure
            rows.append({"item_code": x["item_code"], "warehouse": warehouse,
                         "qty": max(0, held + x["counted_qty"] - x["system_qty"]),
                         "valuation_rate": frappe.db.get_value("Item", x["item_code"],
                                                               "valuation_rate")})
        # ERPNext refuses a count in which nothing differs.
        if any(x["counted_qty"] != x["system_qty"] and x["item_code"] in {r["item_code"] for r in rows}
               for x in c["lines"]):
            self._add(c["id"], {
                "doctype": "Stock Reconciliation", "purpose": "Stock Reconciliation",
                "company": self.company, "set_warehouse": warehouse, "items": rows,
                "expense_account": frappe.db.get_value("Company", self.company,
                                                       "stock_adjustment_account"),
                "cost_center": self._cost_center(), **when},
                submit=True, person="DEMO", when=self._at(c["day"], 17))

    def _quality(self) -> None:
        """Checked against the opening receipt, the one document holding every item."""
        opening = self.ids.get("OPENING")
        for q in self.inv["quality_checks"]:
            if opening:
                self._add(q["id"], {
                    "doctype": "Quality Inspection", "report_date": str(self._day(q["day"])),
                    "inspection_type": "Incoming", "reference_type": "Stock Entry",
                    "reference_name": opening, "item_code": q["item_code"], "sample_size": 5,
                    "inspected_by": MANAGER_USER, "status": q["result"], "remarks": q["remark"],
                    "manual_inspection": 1}, submit=True, person="DEMO", when=self._at(q["day"]))

    def _exceptions(self) -> None:
        from bude_api.services.analytics import exceptions

        for x in self.inv["exceptions"]:
            user = self._user(x["assigned_to"])
            mine = {"allocated_to": user, "description": ["like", "Exception:%"]}
            before = set(frappe.get_all("ToDo", filters=mine, pluck="name"))
            previous = frappe.session.user
            frappe.set_user(user)
            try:
                result = exceptions.report(
                    exception_type=x["type"], item_code=x["item_code"], barcode=x["barcode"],
                    counted_qty=x["counted_qty"], warehouse=self._wh(x["warehouse"]),
                    note=x["note"], allocated_to=user)
            finally:
                frappe.set_user(previous)
            if not (result or {}).get("ok"):
                self._warn(f"exception {x['id']}: {(result or {}).get('message')}")
            for name in set(frappe.get_all("ToDo", filters=mine, pluck="name")) - before:
                self._record("ToDo", name)

    def _assets(self) -> None:
        account = frappe.db.get_value("Account", {"company": self.company, "is_group": 0,
                                                  "account_type": "Fixed Asset"}, "name")
        self._ensure("Asset Category", "Warehouse Equipment", {
            "asset_category_name": "Warehouse Equipment",
            "accounts": [{"company_name": self.company, "fixed_asset_account": account}]})
        self._ensure("Location", "Coimbatore Warehouse", {"location_name": "Coimbatore Warehouse"})
        self._ensure("Item", "EQP-9001", {
            "item_code": "EQP-9001", "item_name": "Warehouse equipment", "stock_uom": "Nos",
            "item_group": "Spares", "is_stock_item": 0, "is_fixed_asset": 1,
            "asset_category": "Warehouse Equipment"})
        team = f"{self.company} Maintenance"
        self._ensure("Asset Maintenance Team", team, {
            "maintenance_team_name": team, "company": self.company,
            "maintenance_manager": MANAGER_USER,
            "maintenance_team_members": [{"team_member": u, "maintenance_role": "Stock User"}
                                         for u in (MANAGER_USER, DEMO_USER)]})
        for a in self.inv["asset_maintenance"]:
            due = self._day(a["due_day"])
            asset = self._insert({
                "doctype": "Asset", "asset_name": a["asset_name"], "item_code": "EQP-9001",
                "company": self.company, "location": "Coimbatore Warehouse", "asset_owner": "Company",
                "is_existing_asset": 1, "asset_type": "Existing Asset", "maintenance_required": 1,
                "purchase_date": str(self._day(-400)), "available_for_use_date": str(self._day(-395)),
                "gross_purchase_amount": 45000, "net_purchase_amount": 45000,
                "asset_quantity": 1}, submit=True)
            plan = asset and self._insert({
                "doctype": "Asset Maintenance", "asset_name": asset, "company": self.company,
                "maintenance_team": team, "asset_maintenance_tasks": [{
                    "maintenance_task": a["task"], "maintenance_type": "Preventive Maintenance",
                    "maintenance_status": "Planned", "periodicity": "Monthly",
                    "start_date": str(due - timedelta(days=30)), "next_due_date": str(due),
                    "assign_to": self._user(a["assigned_to"])}]})
            for log in frappe.get_all("Asset Maintenance Log", {"asset_maintenance": plan or ""},
                                      pluck="name"):
                self._record("Asset Maintenance Log", log)
                self._stamp("Asset Maintenance Log", log, maintenance_status=a["status"],
                            completion_date=str(due) if a["status"] == "Completed" else None)

    # -- sales ------------------------------------------------------------ #
    def _customers(self) -> None:
        for person in ("DEMO", "MANAGER", "EMP-02"):
            title = frappe.db.get_value("Employee", self.people.get(person), "employee_name")
            if title:
                self.ids[f"SP-{person}"] = self._ensure("Sales Person", title, {
                    "sales_person_name": title, "parent_sales_person": "Sales Team", "is_group": 0,
                    "employee": self.people[person]})
        for c in self.sales["customers"]:
            seller = self.ids.get(f"SP-{c['owner']}")
            name = self._add(c["id"], {
                "doctype": "Customer", "customer_name": c["name"], "customer_type": "Company",
                "customer_group": "Commercial", "territory": "India",
                "customer_details": f"{c['industry']}, {c['city']}", "__ignore_mandatory": True,
                # The limit is shown in the app; the bypass keeps old orders loadable.
                "credit_limits": [{"company": self.company, "credit_limit": c["credit_limit"],
                                   "bypass_credit_limit_check": 1}],
                "sales_team": [{"sales_person": seller, "allocated_percentage": 100}]
                if seller else None}, person=c["owner"], when=self._at(-120))
            contacts = [self._contact("Customer", name, p["name"], p["email"], p["phone"],
                                      p["job_title"]) for p in c["contacts"]]
            a = c["address"]
            address = name and self._insert({
                "doctype": "Address", "address_title": c["name"], "address_type": "Billing",
                "address_line1": a["line1"], "city": a["city"], "state": a["state"],
                "country": "India", "pincode": a["pincode"], "latitude": a["latitude"],
                "longitude": a["longitude"],
                "links": [{"link_doctype": "Customer", "link_name": name}]})
            if name and contacts and contacts[0]:
                self._stamp("Customer", name, customer_primary_contact=contacts[0],
                            customer_primary_address=address,
                            email_id=c["contacts"][0]["email"], mobile_no=c["contacts"][0]["phone"])

    def _lines(self, lines: list[dict], **extra) -> list[dict]:
        return [{"item_code": x["item_code"], "qty": x["qty"], "rate": x["rate"], **extra}
                for x in lines]

    def _quotations(self) -> None:
        for q in self.sales["quotations"]:
            name = self._add(q["id"], {
                "doctype": "Quotation", "quotation_to": "Customer",
                "party_name": self.ids.get(q["customer"]), "company": self.company,
                "transaction_date": str(self._day(q["day"])), "ignore_pricing_rule": 1,
                "valid_till": str(self._day(q["valid_until_day"])),
                "items": self._lines(q["lines"])},
                submit=True, person=q["owner"], when=self._at(q["day"]))
            if q["status"] in ("Lost", "Expired"):
                self._stamp("Quotation", name, status=q["status"])

    def _sales_orders(self) -> None:
        for o in self.sales["sales_orders"]:
            due, quote = str(self._day(o["delivery_day"])), self.ids.get(o["quotation"])
            source = dict(frappe.get_all("Quotation Item", {"parent": quote or ""},
                                         ["item_code", "name"], as_list=True))
            rows = self._lines(o["lines"], delivery_date=due, warehouse=self._wh("Stores"))
            for row in rows:
                if row["item_code"] in source:
                    row.update(prevdoc_docname=quote, quotation_item=source[row["item_code"]])
            self._add(o["id"], {
                "doctype": "Sales Order", "customer": self.ids.get(o["customer"]),
                "company": self.company, "transaction_date": str(self._day(o["order_day"])),
                "delivery_date": due, "ignore_pricing_rule": 1, "items": rows},
                submit=True, person=o["owner"], when=self._at(o["order_day"]))

    def _invoices(self) -> None:
        from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
        from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice

        for v in self.sales["invoices"]:
            if v["sales_order"] in self.ids:
                doc = make_sales_invoice(self.ids[v["sales_order"]], ignore_permissions=True)
                wanted = {x["item_code"]: x["qty"] for x in v["lines"]}
                doc.items = [r for r in doc.items if r.item_code in wanted]
                for row in doc.items:
                    row.qty = wanted[row.item_code]
            else:
                doc = frappe.get_doc({"doctype": "Sales Invoice", "company": self.company,
                                      "customer": self.ids.get(v["customer"]),
                                      "ignore_pricing_rule": 1, "items": self._lines(v["lines"])})
            doc.update({**self._posted(v["day"]), "due_date": str(self._day(v["due_day"])),
                        "payment_terms_template": None, "payment_schedule": [], "update_stock": 0})
            name = self._submit_doc(v["id"], doc, v["owner"], self._at(v["day"]))
            if not name or not v["paid_percent"]:
                continue
            total = frappe.db.get_value("Sales Invoice", name, "outstanding_amount")
            amount = round(total * v["paid_percent"] / 100, 2)
            cash = frappe.db.get_value("Company", self.company, "default_cash_account")
            pay = get_payment_entry("Sales Invoice", name, party_amount=amount, bank_account=cash)
            pay.update({"posting_date": str(self._day(v["payment_day"])),
                        "reference_no": f"UTR-{v['id']}",
                        "reference_date": str(self._day(v["payment_day"]))})
            self._submit_doc(f"{v['id']}-PAY", pay, v["owner"], self._at(v["payment_day"]))

    def _returns(self) -> None:
        from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

        for r in self.sales["returns"]:
            if r["invoice"] not in self.ids:
                continue
            doc = make_sales_return(self.ids[r["invoice"]])
            doc.items = [x for x in doc.items if x.item_code == r["item_code"]]
            for row in doc.items:
                row.qty = -r["qty"]
            doc.update({**self._posted(r["day"]), "due_date": str(self._day(r["day"])),
                        "remarks": r["reason"], "payment_schedule": [], "update_stock": 0})
            self._submit_doc(r["id"], doc, "DEMO", self._at(r["day"]))

    def _leads(self) -> None:
        for x in self.sales["leads"]:
            first, _, last = x["person"].partition(" ")
            name = self._add(x["id"], {
                "doctype": "Lead", "first_name": first, "last_name": last, "lead_name": x["person"],
                "company_name": x["organisation"], "job_title": x["job_title"], "city": x["city"],
                "email_id": x["email"], "mobile_no": x["phone"], "status": "Lead",
                "lead_owner": self._user(x["owner"]), "company": self.company, "territory": "India",
                "utm_source": x["source"] if frappe.db.exists("UTM Source", x["source"]) else None,
            }, person=x["owner"], when=self._at(x["created_day"]))
            if name:
                self._note("Lead", name, x["owner"], self._at(x["created_day"], 11), x["need"])

    def _deals(self) -> None:
        customers = {c["id"] for c in self.sales["customers"]}
        for d in self.sales["deals"]:
            name = self._add(d["id"], {
                "doctype": "Opportunity", "company": self.company, "currency": "INR",
                "opportunity_from": "Customer" if d["party"] in customers else "Lead",
                "party_name": self.ids.get(d["party"]), "sales_stage": d["stage"],
                "opportunity_amount": d["amount"], "probability": d["probability"],
                "opportunity_type": "Sales", "status": "Open",
                "opportunity_owner": self._user(d["owner"]),
                "transaction_date": str(self._day(d["created_day"])),
                "expected_closing": str(self._day(d["close_day"]))},
                person=d["owner"], when=self._at(d["created_day"]))
            if d["outcome"] != "Open":
                self._stamp("Opportunity", name,
                            status="Converted" if d["outcome"] == "Won" else "Lost",
                            order_lost_reason=d["lost_reason"])
        for x in self.sales["leads"]:  # adding a deal moves the lead's status on its own
            self._stamp("Lead", self.ids.get(x["id"]), status=x["status"])

    def _note(self, doctype: str, name: str, person: str, when: datetime, text: str) -> None:
        user = self._user(person)
        self._add(None, {"doctype": "Comment", "comment_type": "Comment", "content": text,
                         "reference_doctype": doctype, "reference_name": name,
                         "comment_email": user}, person=person, when=when)

    def _activities(self) -> None:
        for a in self.sales["activities"]:
            doctype = "Lead" if a["about"].startswith("LEAD") else "Opportunity"
            name, when = self.ids.get(a["about"]), self._at(a["day"], 14)
            if not name:
                continue
            if a["type"] == "Note":
                self._note(doctype, name, a["owner"], when, a["text"])
                continue
            medium = {"Call": "Phone", "Email": "Email", "Meeting": "Meeting"}[a["type"]]
            self._add(a["id"], {
                "doctype": "Communication", "communication_type": "Communication",
                "communication_medium": medium, "sent_or_received": "Sent",
                "subject": f"{a['type']}: {a['text'][:60]}", "content": a["text"],
                "sender": self._user(a["owner"]), "communication_date": str(when),
                "reference_doctype": doctype, "reference_name": name, "status": "Linked"},
                person=a["owner"], when=when)

    def _tasks(self) -> None:
        for t in self.sales["tasks"]:
            doctype = "Lead" if t["about"].startswith("LEAD") else "Opportunity"
            self._add(t["id"], {
                "doctype": "ToDo", "description": t["text"], "allocated_to": self._user(t["owner"]),
                "reference_type": doctype, "reference_name": self.ids.get(t["about"]),
                "priority": t["priority"], "status": "Open", "date": str(self._day(t["due_day"]))},
                person=t["owner"], when=self._at(min(-1, t["due_day"] - 5)))

    def _visits(self) -> None:
        for n, v in enumerate(self.sales["visits"]):
            customer, done = self.ids.get(v["customer"]), v["status"] == "Completed"
            start = datetime.combine(self._day(v["day"]), datetime.min.time()).replace(
                hour=10 + n % 7)
            self._add(v["id"], {
                "doctype": "Event", "event_type": "Private", "description": v["notes"],
                "subject": f"{'Field' if done else 'Customer'} visit - {customer}",
                "starts_on": str(start), "ends_on": str(start + timedelta(minutes=45)),
                "status": "Closed" if done else "Open",
                "event_participants": [{"reference_doctype": "Customer",
                                        "reference_docname": customer}]}, person=v["owner"])
            if v["next_follow_up_day"] is not None:
                self._add(None, {
                    "doctype": "ToDo", "description": f"Follow up: {v['notes']}",
                    "reference_type": "Customer", "reference_name": customer, "status": "Open",
                    "allocated_to": self._user(v["owner"]),
                    "date": str(self._day(v["next_follow_up_day"]))}, person=v["owner"])

    def _claims(self) -> None:
        for w in self.sales["warranty_claims"]:
            closed = w["status"] == "Closed"
            self._add(w["id"], {
                "doctype": "Warranty Claim", "customer": self.ids.get(w["customer"]),
                "company": self.company, "item_code": w["item_code"], "status": w["status"],
                "complaint": w["complaint"], "complaint_date": str(self._day(w["day"])),
                "resolution_details": w["resolution"],
                "resolution_date": str(self._at(min(0, w["day"] + 3))) if closed else None,
                "resolved_by": MANAGER_USER if closed else None}, person="DEMO")

    # -- helpdesk --------------------------------------------------------- #
    def _tickets(self) -> None:
        fields = {f.fieldname for f in frappe.get_meta("HD Ticket").fields}
        names = {c["id"]: c["name"] for c in self.sales["customers"]}
        for title in names.values():
            self._ensure("HD Customer", title, {"customer_name": title})
        for t in self.desk["tickets"]:
            raised_by = DEMO_USER if t["raised_by"] == "DEMO" else t["raised_by"]
            opened = self._at(t["opened_day"], t["opened_hour"])
            name = self._add(t["id"], {
                "doctype": "HD Ticket", "subject": t["subject"], "description": t["body"],
                "raised_by": raised_by, "priority": t["priority"], "ticket_type": t["type"],
                "customer": names.get(t["customer"])})
            if not name:
                continue
            for first in frappe.get_all("Communication", {
                    "reference_doctype": "HD Ticket", "reference_name": name}, pluck="name"):
                self._record("Communication", first)
                self._stamp("Communication", first, when=opened, communication_date=opened)
            for n, m in enumerate(t["messages"]):
                if n == 0 and m["text"] == t["body"]:
                    continue  # Helpdesk already made this one from the description
                agent, when = m["from"] == "agent", self._at(m["day"], m["hour"], n)
                self._add(None, {
                    "doctype": "Communication", "communication_type": "Communication",
                    "communication_medium": "Email", "subject": f"Re: {t['subject']}",
                    "sent_or_received": "Sent" if agent else "Received", "content": m["text"],
                    "sender": (self._user(t["assigned_to"]) or MANAGER_USER) if agent else raised_by,
                    "recipients": raised_by if agent else None, "communication_date": str(when),
                    "reference_doctype": "HD Ticket", "reference_name": name, "status": "Linked"},
                    when=when)
            for c in t["internal_notes"]:
                self._add(None, {"doctype": "HD Ticket Comment", "reference_ticket": name,
                                 "content": c["text"], "commented_by": self._user(c["author"])},
                          person=c["author"], when=self._at(c["day"], 16))
            if t["assigned_to"]:
                self._add(None, {
                    "doctype": "ToDo", "reference_type": "HD Ticket", "reference_name": name,
                    "allocated_to": self._user(t["assigned_to"]), "description": t["subject"],
                    "status": "Open" if t["status"] in ("Open", "Replied") else "Closed",
                    "assigned_by": MANAGER_USER})
                self._stamp("HD Ticket", name, _assign=json.dumps([self._user(t["assigned_to"])]))
            replies = [self._at(m["day"], m["hour"]) for m in t["messages"] if m["from"] == "agent"]
            resolved = None if t["resolved_day"] is None else self._at(t["resolved_day"], 17)
            due = opened + timedelta(hours=RESOLVE_HOURS[t["priority"]])
            state = "Fulfilled" if resolved and resolved <= due else \
                "Failed" if (resolved or self.now) > due else "Resolution Due"
            values = {
                "status": t["status"], "opening_date": opened.date(), "opening_time": opened.time(),
                "status_category": {"Replied": "Paused", "Open": "Open"}.get(t["status"], "Resolved"),
                "response_by": opened + timedelta(hours=4), "resolution_by": due,
                "first_responded_on": replies[0] if replies else None,
                "resolution_date": resolved, "agreement_status": state,
                "feedback_rating": (t["rating_1_to_5"] or 0) / 5, "feedback_extra": t["feedback"]}
            self._stamp("HD Ticket", name, when=opened,
                        **{k: v for k, v in values.items() if k in fields})
            self._stamp("HD Ticket", name, owner=raised_by if t["raised_by"] == "DEMO" else MANAGER_USER)

    def _articles(self) -> None:
        for a in self.desk["articles"]:
            key = f"CAT-{a['category']}"
            if key not in self.ids:
                self.ids[key] = frappe.db.get_value(
                    "HD Article Category", {"category_name": a["category"]}
                ) or self._insert({"doctype": "HD Article Category", "category_name": a["category"]})
            self._add(a["id"], {
                "doctype": "HD Article", "title": a["title"], "category": self.ids[key],
                "status": "Published", "author": MANAGER_USER, "content": article_html(a["body"])})
        for r in self.desk["saved_replies"]:
            self._add(r["id"], {"doctype": "HD Saved Reply", "title": r["title"], "scope": "Global",
                                "message": r["text"]}, person="MANAGER")

    def _site_visits(self) -> None:
        """Written on the ticket as notes; real check-ins need GPS from a phone."""
        for v in self.desk["site_visits"]:
            parts = ", ".join(f"{p['qty']} x {p['item_code']}" for p in v["parts_used"] or [])
            text = f"Site visit {v['status'].lower()}. {v['work_done'] or ''}".strip()
            self._add(v["id"], {
                "doctype": "HD Ticket Comment", "reference_ticket": self.ids.get(v["ticket"]),
                "content": f"{text} Parts used: {parts}." if parts else text,
                "commented_by": MANAGER_USER}, person="MANAGER", when=self._at(min(0, v["day"]), 16))


def article_html(body: str) -> str:
    """'Intro. 1. Step one. 2. Step two.' -> a paragraph and a numbered list."""
    steps, position, rest = [], 1, body
    intro, found, rest = rest.partition(f" {position}. ")
    while found:
        position += 1
        step, found, rest = rest.partition(f" {position}. ")
        steps.append(step.strip())
    items = "".join(f"<li>{s}</li>" for s in steps)
    return f"<p>{intro.strip()}</p>" + (f"<ol>{items}</ol>" if items else "")
