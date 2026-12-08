#!/bin/sh
# Rebuild docs/HOW_TO_SCAN.pdf from README.md. Needs pandoc and xelatex.
#   sh docs/make_pdf.sh
set -eu
kit=$(cd "$(dirname "$0")/.." && pwd)
cd "$kit"
version=$(git log -1 --format='%h, %cd' --date=short 2>/dev/null || echo "")
head=$(mktemp)
trap 'rm -f "$head"' EXIT
# pictures where they are in the text, at most a third of the page high; a title block, not a big title page
cat >"$head" <<'TEX'
\usepackage{float}
\floatplacement{figure}{H}
\makeatletter
\def\maxheight{\ifdim\Gin@nat@height>0.36\textheight 0.36\textheight\else\Gin@nat@height\fi}
\makeatother
\usepackage{titling}
\pretitle{\begin{center}\LARGE\bfseries}
\posttitle{\end{center}\vspace{-0.6em}}
\setlength{\droptitle}{-4em}
TEX
pandoc README.md -o docs/HOW_TO_SCAN.pdf --pdf-engine=xelatex --shift-heading-level-by=-1 -H "$head" \
  -M subtitle="Manual" -M date="Version $version · liamlts.github.io/eit-scan-kit" \
  -V mainfont="Helvetica Neue" -V monofont="Menlo" -V fontsize=10pt -V geometry:margin=0.8in \
  -V colorlinks=true -V urlcolor="[HTML]{1F4E9C}" -V linkcolor="[HTML]{1F4E9C}"
echo "wrote docs/HOW_TO_SCAN.pdf ($version)"
