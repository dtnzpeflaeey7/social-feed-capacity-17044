#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
python3 -m unittest tests.test_feed.TestSeedAndBasics.test_seed_is_deterministic tests.test_feed.TestSeedAndBasics.test_zipf_hot_posts_exist tests.test_feed.TestSeedAndBasics.test_feed_sorted_and_shaped
