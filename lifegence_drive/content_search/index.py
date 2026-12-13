"""Reading the text of Drive files into Drive File Content, and searching it.

A file is read in a background job after it is uploaded or replaced, and a scheduled job picks up what was missed (files
from before this existed, a job that failed). The search returns only files the user may read: the candidates are
limited to the user's teams, then each is checked with the same permission function as opening the file.
"""

import frappe
from frappe.utils import cint, now_datetime

from lifegence_drive.content_search import extract, tokens
from lifegence_drive.utils import STATUS_ACTIVE, is_site_file

DOCTYPE = "Drive File Content"
MAX_FILE = 50 * 1024 * 1024
BATCH = 200
CANDIDATES = 200
SNIPPET = 60
NAME_END = "\n"  # the name, then the text of the file


def _source(doc):
	return f"{doc.file_url}:{cint(doc.file_size)}:{doc.file_name}"


def _wanted(doc):
	return not is_site_file(doc) and not cint(doc.is_folder) and doc.file_url and doc.get("status", STATUS_ACTIVE) == STATUS_ACTIVE


def on_file_change(doc, method=None):
	"""After a Drive file is uploaded or its content replaced: read its text in the background."""
	if not _wanted(doc):
		return
	if method == "on_update" and frappe.db.get_value(DOCTYPE, {"file": doc.name}, "source") == _source(doc):
		return  # moved, or changed otherwise: the name and the text are the same
	frappe.enqueue(index_file, queue="long", name=doc.name, enqueue_after_commit=True, job_id=f"drive-content::{doc.name}", deduplicate=True)


def on_file_trash(doc, method=None):
	frappe.db.delete(DOCTYPE, {"file": doc.name})


def index_file(name):
	doc = frappe.get_doc("File", name)
	if not _wanted(doc):
		frappe.db.delete(DOCTYPE, {"file": name})
		return None
	values = {"source": _source(doc), "indexed_on": now_datetime(), "error": None}
	text = ""
	if not extract.is_supported(doc.file_name):
		values["status"] = "Unsupported"
	elif cint(doc.file_size) > MAX_FILE:
		values["status"] = "Too Large"
	else:
		try:
			from lifegence_drive.utils.files import FileManager

			data = FileManager().get_file(doc, log=False).read(MAX_FILE + 1)
			text = tokens.normalize(" ".join(extract.extract(doc.file_name, data).split()))
			values["status"] = "Indexed" if text.strip() else "No Text"
		except Exception as e:
			frappe.clear_messages()
			values.update(status="Failed", error=str(e)[:500])
	# The name is kept with the text: a Japanese word inside a name is found too (the name index matches whole words only)
	content = tokens.normalize(doc.file_name) + NAME_END + text
	values.update(content=content, tokens=tokens.for_index(content) or None)
	existing = frappe.db.get_value(DOCTYPE, {"file": name})
	if existing:
		frappe.db.set_value(DOCTYPE, existing, values, update_modified=False)
	else:
		frappe.get_doc({"doctype": DOCTYPE, "file": name, **values}).db_insert()
	return values["status"]


def index_missing(limit=BATCH):
	"""Scheduled: read the files that have no text yet or were replaced since, a batch at a time."""
	rows = frappe.db.sql(
		"""SELECT f.name FROM `tabFile` f LEFT JOIN `tabDrive File Content` c ON c.file = f.name
		WHERE IFNULL(f.team, '') != '' AND f.is_folder = 0 AND f.status = %(active)s AND IFNULL(f.file_url, '') != ''
			AND (c.name IS NULL OR c.source != CONCAT(f.file_url, ':', IFNULL(f.file_size, 0), ':', f.file_name))
		ORDER BY f.modified DESC LIMIT %(limit)s""",
		{"active": STATUS_ACTIVE, "limit": cint(limit)},
		pluck=True,
	)
	for name in rows:
		index_file(name)
		# A scheduled job over many files: keep what is done if a later file stops the job
		frappe.db.commit()  # nosemgrep: frappe-semgrep-rules.rules.frappe-manual-commit
	return len(rows)


def search(query, teams, user=None, limit=20):
	"""Files whose text has every word of the query, with a piece of the text around the first word."""
	from lifegence_drive.api.permissions import user_has_permission

	terms = [tokens.normalize(t) for t in (query or "").split() if t.strip()]
	match = tokens.for_query(terms)
	if not terms or not match or not teams:
		return []
	rows = frappe.db.sql(
		"""SELECT f.name, f.file_name, f.file_type, f.content_doctype, f.content_docname, f.owner, c.content
		FROM `tabDrive File Content` c JOIN `tabFile` f ON f.name = c.file
		WHERE MATCH(c.tokens) AGAINST (%(match)s IN BOOLEAN MODE)
			AND f.team IN %(teams)s AND f.status = %(active)s AND f.is_folder = 0
		LIMIT %(candidates)s""",
		{"match": match, "teams": tuple(teams), "active": STATUS_ACTIVE, "candidates": CANDIDATES},
		as_dict=True,
	)
	out = []
	for r in rows:
		content = r.pop("content") or ""
		if not all(t in content for t in terms):
			continue  # the pairs of characters were there, but not side by side
		if not user_has_permission(r.name, "read", user):
			continue
		text = content.split(NAME_END, 1)[-1]
		at = text.find(terms[0])
		if at >= 0:
			start = max(0, at - SNIPPET // 2)
			end = at + len(terms[0]) + SNIPPET
			r["snippet"] = ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")
		out.append(r)
		if len(out) >= limit:
			break
	return out
