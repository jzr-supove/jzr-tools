# jzr doc

## jzr doc convert

```text
Usage: jzr doc convert [OPTIONS] [SOURCES]...

  Convert Word, PowerPoint and OpenDocument files to PDF or to each other.

  Word files (.docx, .doc, .odt, .rtf) become pdf, docx, doc, odt or rtf; slides (.pptx,
  .ppt, .odp, .ppsx, .pps) become pdf, pptx, ppt or odp, one slide per PDF page. List
  SOURCES, or leave them out to convert every file in --dir that can become the target
  format and is not in it already. Each result is written beside its source unless -o or
  --outdir says otherwise.

  The work is done by the LibreOffice installed on this machine, run with settings of
  its own, so a LibreOffice you have open is left alone and macros stay off.
  Spreadsheets and password-protected files are refused, and fonts that are not
  installed are replaced, which can move line breaks.

Options:
  -d, --dir DIRECTORY             Directory to scan when no SOURCES are listed.
                                  [default: .]
  -p, --pattern TEXT              Regex filter applied to candidate filenames.
  -r, --recursive                 Recurse into subdirectories while scanning.
  -o, --output FILE               Write the one listed SOURCE to this file.
  --outdir DIRECTORY              Write outputs here instead of beside each source.
  -t, --to [pdf|docx|doc|odt|rtf|pptx|ppt|odp]
                                  Target format. Taken from --output when left out.
  --pdfa                          With PDF output, write PDF/A-2b, for archives and
                                  portals that ask for it.
  --overwrite                     Replace existing output files.
  --dry-run                       Show what would be converted; write nothing.
```

Examples:

- `jzr doc convert report.docx deck.pptx --to pdf` - writes report.pdf and deck.pdf
- `jzr doc convert old.doc --to docx` - writes old.docx
- `jzr doc convert -d homework -r --to pdf --outdir pdfs` - every document under homework/
- `jzr doc convert thesis.odt -o thesis.pdf --pdfa` - PDF/A-2b; the format comes from -o
