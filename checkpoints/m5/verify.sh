#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
python3 audit/verify_all.py --quick
