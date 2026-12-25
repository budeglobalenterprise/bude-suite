"""Give every Bude app its screens and default role permissions.

Frappe marks all patches as done on a fresh install without running them, so
the four seed patches never ran there and users saw "No access". This runs
from `after_install`, and once as a patch for sites already installed that way.

An app that has any screens is left alone: an administrator may have changed
its permissions since.
"""

import frappe

from . import (
    seed_helpdesk_mobile_screens_v2,
    seed_hr_mobile_screens,
    seed_inventory_mobile_screens,
    seed_sales_mobile_screens,
)

SEEDS = (
    seed_helpdesk_mobile_screens_v2,
    seed_hr_mobile_screens,
    seed_inventory_mobile_screens,
    seed_sales_mobile_screens,
)


def execute():
    for seed in SEEDS:
        if not frappe.db.exists("Mobile App Screen", {"app": seed.APP_KEY}):
            seed.execute()
