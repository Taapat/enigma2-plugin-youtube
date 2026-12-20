#!/bin/bash
# Checks po/ without changing the tree (run from the repository root with the
# gettext tools in PATH):
#   1. msgfmt -c on every .po (syntax, format strings, header)
#   2. YouTube.pot up to date with the _() strings of src/ (the xgettext call
#      of translations.yml)
#   3. every .po has exactly the msgids of the .pot
# 1 is an error. 2 and 3 are warnings: new _() strings come in English first,
# the .pot and .po files follow with the translations.yml workflow. Fuzzy
# entries are warnings too.
# Errors: exit 1. Output uses GitHub annotations when GITHUB_ACTIONS is set.

set -u
export LC_ALL=C
rc=0

err() {
	if [[ -n "${GITHUB_ACTIONS:-}" ]]; then echo "::error file=$1::$2"; else echo "ERROR $1: $2"; fi
	rc=1
}
warn() {
	if [[ -n "${GITHUB_ACTIONS:-}" ]]; then echo "::warning file=$1::$2"; else echo "WARNING $1: $2"; fi
}

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# 1. msgfmt -c, statistics
for po in po/*.po; do
	if ! out=$(msgfmt -c --statistics -o "$tmp/new.mo" "$po" 2>&1); then
		err "$po" "msgfmt -c failed: $(echo "$out" | head -3 | tr '\n' ' ')"
		continue
	fi
	echo "$po: $out"
	case "$out" in *fuzzy*) warn "$po" "fuzzy entries (not used at runtime): $out";; esac
done

# 2. pot up to date
xgettext --no-wrap --no-location --omit-header -L Python --from-code=UTF-8 -kpgettext:1c,2 \
	--add-comments="TRANSLATORS:" -d YouTube -s -o "$tmp/new.pot" $(find src -type f -name '*.py' | sort)
if ! diff -u po/YouTube.pot "$tmp/new.pot" > "$tmp/pot.diff"; then
	n=$(grep -c '^+msgid "' "$tmp/pot.diff" || true)
	o=$(grep -c '^-msgid "' "$tmp/pot.diff" || true)
	warn po/YouTube.pot "not up to date with the _() strings ($n new, $o gone): the translations workflow brings them in"
	head -40 "$tmp/pot.diff"
fi

# 3. po msgids == pot msgids
for po in po/*.po; do
	n=$(msgcomm --no-wrap --less-than=2 -u po/YouTube.pot "$po" 2>/dev/null | grep -c '^msgid "' || true)
	# msgcomm prints nothing for equal sets, else the header (msgid "") plus
	# the differing entries
	if [[ "$n" != 0 ]]; then
		warn "$po" "$((n - 1)) msgid(s) differ from YouTube.pot: run the translations workflow"
	fi
done

[[ "$rc" = 0 ]] && echo "translations OK"
exit $rc
