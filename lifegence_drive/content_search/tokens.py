"""Words of a text for MariaDB's FULLTEXT index, Japanese included.

The index splits only at spaces and punctuation, so Japanese, written without spaces, would be one long word. Runs of
kanji, kana and hangul are therefore cut into overlapping pairs of characters (bigrams); other words are kept whole.
The index also ignores words shorter than three characters (innodb_ft_min_token_size), so every word gets a one-letter
prefix. The same is done to the query: a text matches when it has every pair of the query, and the matches are then
checked against the text itself, since the pairs may stand apart.
"""

import re
import unicodedata

PREFIX = "q"
CJK = "々〆぀-ヿ㐀-䶿一-鿿豈-﫿가-힯ー"
RUNS = re.compile(f"[{CJK}]+|[0-9a-z]+")


def normalize(text):
	"""Full-width letters to half-width, half-width kana to full-width, lower case."""
	return unicodedata.normalize("NFKC", text or "").lower()


def words(text):
	out = []
	for run in RUNS.findall(normalize(text)):
		if run[0].isascii():
			out.append(run)
		elif len(run) == 1:
			out.append(run)
		else:
			out.extend(run[i : i + 2] for i in range(len(run) - 1))
	return out


def for_index(text):
	return " ".join(PREFIX + w for w in dict.fromkeys(words(text)))


def for_query(terms):
	"""A boolean-mode query that needs every word of every term; None when a term has no word to look for."""
	needed = []
	for term in terms:
		ws = words(term)
		if not ws or any(not w.isascii() and len(w) == 1 for w in ws):
			return None  # a single kanji or kana is not in the index
		needed.extend(ws)
	# A Latin word may be the start of a longer one: invoice finds invoices
	return " ".join("+" + PREFIX + w + ("*" if w.isascii() else "") for w in dict.fromkeys(needed))
