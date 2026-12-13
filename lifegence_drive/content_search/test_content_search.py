# Copyright (c) 2026, Lifegence Corporation and Contributors
# See license.txt

"""Search by what a file says: reading the text, Japanese words, and only files the user may read."""

import io
import zipfile
from io import BytesIO
from unittest.mock import patch

import frappe
from werkzeug.datastructures import FileStorage

try:
    from frappe.tests import IntegrationTestCase
except ImportError:  # Frappe v15
    from frappe.tests.utils import FrappeTestCase as IntegrationTestCase

from lifegence_drive.api.files import create_folder, search, upload_file
from lifegence_drive.content_search import extract, index, tokens

OWNER = "drive-content-owner@test.io"
OUTSIDER = "drive-content-outsider@test.io"


def make_user(email):
    if not frappe.db.exists("User", email):
        frappe.get_doc(
            doctype="User", email=email, first_name=email.split("@")[0], send_welcome_email=0
        ).insert(ignore_permissions=True)


def office(kind, texts):
    """A minimal Office file with the given paragraphs (Word), slides (PowerPoint) or cells (Excel)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        if kind == "docx":
            body = "".join(f'<w:p><w:r><w:t xml:space="preserve">{t}</w:t></w:r></w:p>' for t in texts)
            zf.writestr("word/document.xml", f"<w:document><w:body>{body}</w:body></w:document>")
        elif kind == "pptx":
            for i, t in enumerate(texts, 1):
                zf.writestr(f"ppt/slides/slide{i}.xml", f"<p:sld><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>")
        elif kind == "xlsx":
            cells = "".join(f"<si><t>{t}</t></si>" for t in texts)
            zf.writestr("xl/sharedStrings.xml", f"<sst>{cells}</sst>")
    return buf.getvalue()


def pdf(text):
    """A one-page PDF with a line of Latin text."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for o in offsets:
        out.write(f"{o:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    return out.getvalue()


class TestExtract(IntegrationTestCase):
    def test_kinds_of_files(self):
        self.assertIn("契約書の更新", extract.extract("a.docx", office("docx", ["契約書の更新", "第2条"])))
        self.assertIn("売上の見通し", extract.extract("a.pptx", office("pptx", ["売上の見通し"])))
        self.assertIn("請求先", extract.extract("a.xlsx", office("xlsx", ["請求先", "金額"])))
        self.assertIn("Quarterly report", extract.extract("a.pdf", pdf("Quarterly report")))
        self.assertEqual(extract.extract("a.txt", "見積書".encode("cp932")), "見積書")
        self.assertIn("本文", extract.extract("a.html", "<p>本文&amp;</p>".encode()))
        with self.assertRaises(extract.Unsupported):
            extract.extract("a.png", b"\x89PNG")
        self.assertEqual(extract.extract("broken.docx", b"not a zip"), "")

    def test_words(self):
        self.assertEqual(tokens.words("契約書 ABC"), ["契約", "約書", "abc"])
        # Full-width letters and half-width kana are made the same as the usual ones
        self.assertEqual(tokens.words("ＡＢＣ ｹｲﾔｸ"), ["abc", "ケイ", "イヤ", "ヤク"])
        self.assertEqual(tokens.for_query(["契約"]), "+q契約")
        self.assertEqual(tokens.for_query(["invoice"]), "+qinvoice*")
        self.assertIsNone(tokens.for_query(["契"]))  # one kanji is not in the index


class TestContentSearch(IntegrationTestCase):
    def setUp(self):
        frappe.db.set_single_value("Drive Disk Settings", "flat", 0)
        for user in (OWNER, OUTSIDER):
            make_user(user)
        frappe.set_user(OWNER)
        self.word = "検索試験" + frappe.generate_hash(length=4)  # unique to this run
        self.team = frappe.get_doc(
            {"doctype": "Drive Team", "title": "Content Test " + frappe.generate_hash(length=8)}
        ).insert(ignore_permissions=True).name
        self.folder = create_folder(self.team, "Docs")

    def tearDown(self):
        frappe.set_user("Administrator")
        # The FULLTEXT index of InnoDB takes in a row only when it is committed, so these tests commit: clean up
        for name in frappe.get_all("File", filters={"team": self.team}, pluck="name"):
            frappe.db.delete(index.DOCTYPE, {"file": name})
            frappe.db.delete("File", name)
        frappe.db.delete("Drive Team Member", {"parent": self.team})
        frappe.db.delete("Drive Team", self.team)
        # Undo what the test committed
        frappe.db.commit()  # nosemgrep: frappe-semgrep-rules.rules.frappe-manual-commit

    def upload(self, name, data):
        req = frappe._dict(files={"file": FileStorage(stream=BytesIO(data), filename=name)})
        with patch.object(frappe, "request", req, create=True), patch.dict(
            frappe.form_dict, {"uuid": frappe.generate_hash(length=8)}, clear=True
        ), patch.object(frappe, "enqueue"):
            name = upload_file(self.team, len(data), parent=self.folder.name).name
        index.index_file(name)
        # The FULLTEXT index sees committed rows only
        frappe.db.commit()  # nosemgrep: frappe-semgrep-rules.rules.frappe-manual-commit
        return name

    def names(self, query, user=OWNER):
        frappe.set_user(user)
        try:
            return {r["name"]: r for r in search(query)}
        finally:
            frappe.set_user(OWNER)

    def test_found_by_what_it_says(self):
        doc = self.upload("memo.docx", office("docx", [f"{self.word}の契約書は来月更新します"]))
        txt = self.upload("note.txt", f"今月の{self.word}と請求".encode())
        found = self.names(f"{self.word} 契約書")
        self.assertIn(doc, found)
        self.assertNotIn(txt, found)
        self.assertIn("契約書", found[doc]["snippet"])
        self.assertEqual(set(self.names(self.word)) & {doc, txt}, {doc, txt})
        # The pairs of characters of 契約書 are in the note, but not side by side
        self.upload("apart.txt", f"{self.word} 契約 と 約書".encode())
        self.assertEqual(set(self.names(f"{self.word} 契約書")) & {doc, txt}, {doc})

    def test_japanese_word_inside_a_name(self):
        image = self.upload(f"{self.word}見積書.png", b"\x89PNG")
        self.assertEqual(frappe.db.get_value(index.DOCTYPE, {"file": image}, "status"), "Unsupported")
        self.assertIn(image, self.names(f"{self.word}見積"))

    def test_only_files_the_user_may_read(self):
        doc = self.upload("secret.txt", f"{self.word} 人事評価".encode())
        self.assertIn(doc, self.names(self.word))
        self.assertNotIn(doc, self.names(self.word, OUTSIDER))
        with patch("lifegence_drive.api.permissions.user_has_permission", return_value=False):
            self.assertNotIn(doc, self.names(self.word))
        # Files in the trash are not found
        frappe.db.set_value("File", doc, "status", "Inactive")
        # The FULLTEXT index sees committed rows only
        frappe.db.commit()  # nosemgrep: frappe-semgrep-rules.rules.frappe-manual-commit
        self.assertNotIn(doc, self.names(self.word))

    def test_read_again_when_replaced_or_renamed_and_forgotten_when_deleted(self):
        doc = self.upload("plan.txt", f"{self.word} 旧版".encode())
        file = frappe.get_doc("File", doc)
        with patch.object(frappe, "enqueue") as enqueue:
            index.on_file_change(file, "on_update")
            enqueue.assert_not_called()  # nothing changed
            file.file_name = "plan2.txt"
            index.on_file_change(file, "on_update")
            enqueue.assert_called_once()
        frappe.db.set_value(index.DOCTYPE, {"file": doc}, "source", "old")
        self.assertGreaterEqual(index.index_missing(), 1)
        self.assertNotEqual(frappe.db.get_value(index.DOCTYPE, {"file": doc}, "source"), "old")
        index.on_file_trash(file)
        self.assertFalse(frappe.db.exists(index.DOCTYPE, {"file": doc}))
