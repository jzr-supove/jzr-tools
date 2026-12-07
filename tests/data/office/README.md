# Office documents for the tests

Copied from the jzr.uz website repo, `frontend/tests/fixtures/office/`, where they are
made by that folder's `generate.py` (it needs desktop `soffice` and `pdfinfo`). They are
our own files, small on purpose (about 0.8 MB). `generate.py` is not copied here: to change
a document, rebuild it in the website repo and copy the result over. Do not edit these
files by hand, and keep them byte for byte (see `.gitattributes`).

`manifest.json` holds the page or slide count of the desktop LibreOffice PDF for each
convertible file, and the three text markers (Latin, Cyrillic, Uzbek with U+02BB) that
must be extractable from the first page. Every page or slide also has its document tag
(`JZRTAG-REPORT`, `JZRTAG-LETTER`, `JZRTAG-DECK`) in its heading.

| File | What it is | Pages |
| --- | --- | --- |
| `report.docx`, `report.doc`, `report.rtf` | Calibri report with a table and an image | 3 |
| `letter.odt` | shorter letter | 2 |
| `deck.pptx`, `deck.ppt`, `deck.odp`, `deck.ppsx` | 16:9 deck with an image | 4 |
| `sheet.xlsx`, `sheet.xls`, `sheet.ods`, `sheet.csv` | spreadsheets, refused by `jzr doc convert` | n/a |
| `encrypted.docx` | `report.docx` with the password `secret123` (an OLE2 container) | n/a |
| `renamed.docx` | PNG bytes named `.docx` (LibreOffice alone would draw it as a picture) | n/a |
| `renamed.doc` | plain text named `.doc` (LibreOffice alone would open it as text) | n/a |
| `damaged.docx` | ZIP signature followed by garbage; LibreOffice fails on it | n/a |

`deck.pps` is not stored: the tests copy `deck.ppt` under that name.

The page counts hold only where Carlito stands in for Calibri, so the tests that use
`manifest.json` compare them only for a PDF whose fonts include Carlito.
