import sys
from unittest.mock import MagicMock, patch

with patch.dict(sys.modules, {"frappe": sys.modules.get("frappe") or MagicMock()}):
    from bude_api.patches import seed_missing_mobile_screens as patch_module

from bude_api import hooks


def _run(existing):
    seeds = [MagicMock(APP_KEY=key) for key in ("helpdesk", "hr", "inventory", "sales")]
    with patch.object(patch_module, "SEEDS", seeds), patch.object(patch_module, "frappe") as frappe:
        frappe.db.exists.side_effect = lambda doctype, filters: filters["app"] in existing
        patch_module.execute()
    return {seed.APP_KEY for seed in seeds if seed.execute.called}


def test_a_new_site_gets_every_app():
    assert _run(existing=set()) == {"helpdesk", "hr", "inventory", "sales"}


def test_apps_that_already_have_screens_are_left_alone():
    assert _run(existing={"inventory"}) == {"helpdesk", "hr", "sales"}


def test_it_runs_on_install_and_covers_the_real_seeds():
    assert "bude_api.patches.seed_missing_mobile_screens.execute" in hooks.after_install
    assert {seed.APP_KEY for seed in patch_module.SEEDS} == {"helpdesk", "hr", "inventory", "sales"}
