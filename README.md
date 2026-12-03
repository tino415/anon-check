# anon-check

An offline filter that reports personal data in text on stdin, or masks it with typed tokens.

```
anon-check < note.txt                                # line:col len TYPE score
anon-check --csv < list.csv                          # row:column:col len TYPE score
anon-check --xlsx < book.xlsx                        # sheet:row:column:col len TYPE score
anon-check --xlsx --mask --only PERSON < in.xlsx > out.xlsx
```

`--xlsx` reads cells and formulas and refuses a workbook with anything else (charts, comments, pivot tables), listing what it refused. Row 1 of each sheet is its header and is never masked; a column where more than half of the filled cells are found as one type is masked whole. Formulas keep their text and lose their stored results.

A plain `--xlsx` report lists the findings per cell; the column rule applies under `--mask` only. A finding in a sheet name or a defined name goes to stderr as its position and type, exits 1, and `--mask` then writes nothing.
