#!/bin/bash
# bash check_bible_numbering.sh  --cache-path ../bible_api_cache.json
# 
# 0 3 * * * /bin/bash /var/www/walkasjesus/current/walkasjesus_website/walkasjesus_website/check_bible_numbering.sh --cache-path /var/www/walkasjesus/current/walkasjesus_website/bible_api_cache.json >> /var/log/walkasjesus/bible-numbering.log 2>&1

set -e

cd "$(dirname "$0")"

if [[ -f ./venv/Scripts/activate ]]; then
    source ./venv/Scripts/activate
elif [[ -f ./venv/bin/activate ]]; then
    source ./venv/bin/activate
else
    echo "ERROR: cannot find environment binary" >&2
    exit 1
fi

export BIBLE_API_OFFLINE=1
python3 manage.py check_bible_numbering "$@"
