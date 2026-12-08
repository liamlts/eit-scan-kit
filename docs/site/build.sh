#!/bin/sh
# Put the website together in OUT_DIR: this front page, the practice page (web/) and the PDF guide.
# GitHub runs it on every push to main (.github/workflows/pages.yml); run it yourself to look first:
#   sh docs/site/build.sh /tmp/site && python3 -m http.server -d /tmp/site
set -eu
here=$(cd "$(dirname "$0")" && pwd)
kit=$(cd "$here/../.." && pwd)
out=$1
version=$(git -C "$kit" log -1 --format='%h, %cd' --date=short 2>/dev/null || echo "local copy")
rm -rf "$out"
mkdir -p "$out/web" "$out/docs"
sed "s|__VERSION__|$version|" "$here/index.html" >"$out/index.html"
cp "$here/site.css" "$here/fig_water.png" "$out/"
for f in index.html style.css practice.js eit_core.js practice_data.js; do cp "$kit/web/$f" "$out/web/"; done
cp "$kit/docs/HOW_TO_SCAN.pdf" "$out/docs/"
echo "site in $out (version $version)"
