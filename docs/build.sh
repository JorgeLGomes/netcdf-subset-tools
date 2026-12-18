#!/usr/bin/env bash
# Gera manual.html/manual.pdf e niveis.html/niveis.pdf a partir dos .md.
# Requer pandoc e weasyprint (pip install weasyprint).
set -e
cd "$(dirname "$0")"
for doc in manual niveis; do
  pandoc "$doc.md" -s --toc --toc-depth=2 -N --highlight-style=tango --css style.css --embed-resources -o "$doc.html"
  weasyprint "$doc.html" "$doc.pdf"
done
