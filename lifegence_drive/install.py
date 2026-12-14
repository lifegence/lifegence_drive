import frappe


def after_install():
    index_check = frappe.db.sql(
        """SHOW INDEX FROM `tabFile` WHERE Key_name = 'drive_file_name_fts_idx'"""
    )
    if not index_check:
        # Frappe 16.65 runs after_install before its commit; DDL must go through sql_ddl
        frappe.db.sql_ddl(
            """ALTER TABLE `tabFile` ADD FULLTEXT INDEX drive_file_name_fts_idx (file_name)"""
        )
