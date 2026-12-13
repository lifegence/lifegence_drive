import frappe
from frappe.model.document import Document

INDEX = "drive_file_content_fts_idx"


class DriveFileContent(Document):
	pass


def on_doctype_update():
	"""The FULLTEXT index on the search words (see content_search/tokens.py); Frappe makes only plain indexes."""
	if not frappe.db.sql("SHOW INDEX FROM `tabDrive File Content` WHERE Key_name = %s", INDEX):
		frappe.db.sql_ddl(f"ALTER TABLE `tabDrive File Content` ADD FULLTEXT INDEX {INDEX} (tokens)")
