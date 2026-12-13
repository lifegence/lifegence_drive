"""Text of a file, for the search: PDF, Word, Excel, PowerPoint and plain text.

Office files are read as the zip of XML they are, with no library beyond the standard one: only the text runs are taken,
so a file that is not what its name says gives no text instead of failing. Every read is bounded, so that a small file
that unpacks to a huge one (a zip bomb) cannot use up the memory of the worker.
"""

import html
import io
import re
import zipfile

MAX_MEMBER = 64 * 1024 * 1024  # bytes read from one part of an Office file
MAX_TEXT = 2_000_000  # characters kept for one file

OFFICE_PARTS = {
	"docx": (re.compile(r"^word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$"), re.compile(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>"), "</w:p>"),
	"pptx": (re.compile(r"^ppt/(slides/slide|notesSlides/notesSlide)\d+\.xml$"), re.compile(r"<a:t(?:\s[^>]*)?>([^<]*)</a:t>"), "</a:p>"),
	"xlsx": (re.compile(r"^xl/(sharedStrings|worksheets/sheet\d+)\.xml$"), re.compile(r"<t(?:\s[^>]*)?>([^<]*)</t>"), "</si>"),
}
TEXT_KINDS = {"txt", "csv", "tsv", "md", "json", "xml", "html", "htm", "log"}
PDF_KINDS = {"pdf"}


class Unsupported(Exception):
	"""A kind of file whose text is not read (images, old binary Office files, archives...)."""


def kind_of(file_name):
	return file_name.rsplit(".", 1)[-1].lower() if "." in (file_name or "") else ""


def is_supported(file_name):
	k = kind_of(file_name)
	return k in OFFICE_PARTS or k in TEXT_KINDS or k in PDF_KINDS


def extract(file_name, data: bytes) -> str:
	k = kind_of(file_name)
	if k in OFFICE_PARTS:
		text = _office(data, *OFFICE_PARTS[k])
	elif k in PDF_KINDS:
		text = _pdf(data)
	elif k in TEXT_KINDS:
		text = _decode(data)
		if k in ("html", "htm", "xml"):
			text = html.unescape(re.sub(r"<[^>]+>", " ", text))
	else:
		raise Unsupported(k)
	return text[:MAX_TEXT]


def _office(data, parts, runs, paragraph_end):
	out, size = [], 0
	try:
		zf = zipfile.ZipFile(io.BytesIO(data))
	except zipfile.BadZipFile:
		return ""
	names = sorted((n for n in zf.namelist() if parts.match(n)), key=_natural)
	for name in names:
		with zf.open(name) as fh:
			xml = fh.read(MAX_MEMBER).decode("utf-8", "ignore")
		for chunk in xml.split(paragraph_end):
			line = "".join(html.unescape(t) for t in runs.findall(chunk))
			if line.strip():
				out.append(line)
				size += len(line)
		if size > MAX_TEXT:
			break
	return "\n".join(out)


def _natural(name):
	return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name)]


def _pdf(data):
	from pypdf import PdfReader

	reader = PdfReader(io.BytesIO(data))
	if reader.is_encrypted:
		try:
			reader.decrypt("")
		except Exception:
			return ""
	out, size = [], 0
	for page in reader.pages:
		text = page.extract_text() or ""
		out.append(text)
		size += len(text)
		if size > MAX_TEXT:
			break
	return "\n".join(out)


def _decode(data):
	for encoding in ("utf-8-sig", "cp932", "euc_jp"):
		try:
			return data.decode(encoding)
		except UnicodeDecodeError:
			continue
	return data.decode("utf-8", "ignore")
