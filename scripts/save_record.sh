#!/bin/bash
# Bring the record of used moments to main, also when somebody else pushed in the meantime. Red when it could not.
set +e
rm -rf /tmp/keep; mkdir -p /tmp/keep
for f in data/shorts_used.json data/shorts_passed.json; do [ -f "$f" ] && cp "$f" /tmp/keep/; done
git config user.name "github-actions[bot]"
git config user.email "github-actions[bot]@users.noreply.github.com"
for i in 1 2 3 4; do
  git fetch -q origin main && git reset -q --hard origin/main
  cp /tmp/keep/*.json data/
  for f in data/shorts_used.json data/shorts_passed.json; do [ -f "$f" ] && git add -f "$f"; done
  if git diff --staged --quiet; then echo "nothing new to save"; exit 0; fi
  git commit -q -m "chore: AYA Shorts record [skip ci]" && git push -q origin HEAD:main && echo "record saved" && exit 0
  sleep $((5 * i))
done
echo "THE RECORD WAS NOT SAVED"
exit 1
