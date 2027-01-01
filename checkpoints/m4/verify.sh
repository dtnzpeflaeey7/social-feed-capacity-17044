#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
python3 -m unittest tests.test_feed.TestCounters tests.test_feed.TestLeaderboardAndBackpressure
