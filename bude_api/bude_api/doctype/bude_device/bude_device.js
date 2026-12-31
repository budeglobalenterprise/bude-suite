frappe.ui.form.on("Bude Device", {
	refresh(frm) {
		if (frm.is_new() || !frm.doc.enabled || !frm.perm[0]?.write) return;
		frm.add_custom_button(__("Revoke"), () =>
			frappe.confirm(
				__("Sign this device out? Work it has not sent yet is lost."),
				() => frm.set_value("enabled", 0).then(() => frm.save())
			)
		).addClass("btn-danger");
	},
});
