# Copyright (c) 2026, Lifegence Corporation and Contributors
# See license.txt

import frappe
from frappe.client import get_count, insert

import lifegence_drive.api.scripts as scripts
from lifegence_drive.api.permissions import get_teams, get_user_access
from lifegence_drive.api.product import disk_settings
from lifegence_drive.patches import make_team_files_private
from lifegence_drive.tests.utils import OTHER, OWNER, THIRD, DriveTestCase, add_member, make_file, make_team


class TestAccessAndTeamsOfOtherPeople(DriveTestCase):
    def setUp(self):
        super().setUp()
        self.file = make_file(self.team, "private.txt", "private")

    def test_access_of_other_people_needs_share_access(self):
        frappe.set_user(OTHER)
        with self.assertRaises(frappe.PermissionError):
            get_user_access(self.file.name, user=OWNER)
        with self.assertRaises(frappe.PermissionError):
            get_user_access(self.file.name, team=1)
        # Their own access is still answered
        self.assertFalse(get_user_access(self.file.name)["read"])

        frappe.set_user(OWNER)
        self.file.share(user=OTHER, read=1, share=1)
        frappe.set_user(OTHER)
        self.assertTrue(get_user_access(self.file.name, user=OWNER)["write"])

    def test_teams_are_always_the_callers(self):
        other_team = make_team(OTHER)
        frappe.set_user(THIRD)
        self.assertNotIn(self.team, frappe.call(get_teams, user=OWNER))
        self.assertNotIn(other_team, frappe.call(get_teams, user=OTHER, details=1))

    def test_team_members_cannot_be_added_through_generic_apis(self):
        add_member(self.team, OTHER)
        for user in (OTHER, THIRD):
            frappe.set_user(user)
            with self.subTest(user=user), self.assertRaises(frappe.PermissionError):
                insert(
                    {
                        "doctype": "Drive Team Member",
                        "parent": self.team,
                        "parenttype": "Drive Team",
                        "parentfield": "users",
                        "user": user,
                        "access_level": 2,
                    }
                )
        frappe.set_user("Administrator")
        levels = {m.user: m.access_level for m in frappe.get_doc("Drive Team", self.team).users}
        self.assertEqual(levels, {OWNER: 2, OTHER: 1})


class TestDiskSettings(DriveTestCase):
    def tearDown(self):
        frappe.local.request = None
        super().tearDown()

    def test_guests_cannot_call_it(self):
        frappe.set_user("Guest")
        with self.assertRaises(frappe.PermissionError):
            frappe.is_whitelisted(disk_settings)

    def test_people_only_get_the_preview_size(self):
        frappe.set_user(OTHER)
        frappe.local.request = frappe._dict(method="GET")
        self.assertEqual(set(disk_settings()), {"preview_size"})

    def test_people_cannot_change_it(self):
        frappe.set_user(OTHER)
        for method in ("POST", "PUT", "DELETE"):
            frappe.local.request = frappe._dict(method=method)
            with self.subTest(method=method), self.assertRaises(frappe.PermissionError):
                disk_settings(preview_size=1)
        self.assertNotEqual(frappe.db.get_single_value("Drive Disk Settings", "preview_size"), 1)


class TestGenericFileLists(DriveTestCase):
    def setUp(self):
        super().setUp()
        self.file = make_file(self.team, "plan.txt", "plan")

    def listed(self):
        return set(frappe.get_list("File", filters={"team": self.team}, pluck="name", limit_page_length=0))

    def test_team_files_are_private(self):
        self.assertTrue(frappe.db.get_value("File", self.file.name, "is_private"))
        self.assertTrue(frappe.db.get_value("File", self.home, "is_private"))

    def test_other_peoples_team_files_are_not_listed(self):
        # A row saved before team files were always private
        frappe.db.set_value("File", self.file.name, "is_private", 0)
        frappe.set_user(OTHER)
        self.assertNotIn(self.file.name, self.listed())
        self.assertEqual(get_count("File", filters={"name": self.file.name}), 0)

        frappe.set_user(OWNER)
        self.assertIn(self.file.name, self.listed())

    def test_the_patch_makes_old_team_files_private(self):
        frappe.db.set_value("File", self.file.name, "is_private", 0)
        make_team_files_private.execute()
        self.assertTrue(frappe.db.get_value("File", self.file.name, "is_private"))


class TestDiskSyncIsGone(DriveTestCase):
    def test_disk_sync_methods_do_not_exist(self):
        for name in ("sync_preview", "sync_from_disk"):
            with self.subTest(name=name):
                self.assertFalse(hasattr(scripts, name))
