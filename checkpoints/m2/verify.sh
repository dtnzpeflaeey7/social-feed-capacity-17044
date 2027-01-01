#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
python3 -m unittest tests.test_feed.TestReadPath tests.test_feed.TestStackShape.test_composite_feed_index_declared
