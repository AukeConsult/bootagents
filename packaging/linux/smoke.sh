#!/bin/sh
# Smoke test of the unpacked Linux package, run in a clean image (see Dockerfile): the page and the API answer, a task goes
# through the lead and its sub-agents, and the web and sql executables start. Usage: smoke.sh <folder with the three builds>
# It uses no API key, so the agents answer with the offline stand-in; that is enough to show every process can start.
set -eu
dir="${1:?usage: smoke.sh <folder holding bootagents, bootagents-web and bootagents-sql>}"
cd "$dir"
log=/tmp/server.log

echo "== the web and sql builds start"
./bootagents-web/bootagents-web web --help > /dev/null
./bootagents-sql/bootagents-sql sql --help > /dev/null

echo "== the server starts"
./bootagents/bootagents server > "$log" 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null || true' EXIT
port=""
for _ in $(seq 1 90); do
  port=$(sed -n 's|^page: http://127.0.0.1:\([0-9][0-9]*\).*|\1|p' "$log" | head -1)
  [ -n "$port" ] && break
  kill -0 "$server" 2>/dev/null || { cat "$log"; echo "the server exited before it was up"; exit 1; }
  sleep 1
done
[ -n "$port" ] || { cat "$log"; echo "the server never printed the address of the page"; exit 1; }
url="http://127.0.0.1:$port"
echo "page on $url"

echo "== the pages and the API answer"
for page in / /agents /roles /skills /workers /skillsets /interfaces; do curl -fsS "$url$page" | grep -q "Agent monitor"; echo "$page"; done
curl -fsS "$url/static/app.js" | grep -q mountMenu
curl -fsS "$url/api/skills" | grep -q word_counter
# the catalog is read from the skill files inside the build: every built-in role must be there (the sql ones are the newest)
for role in lead generalist word_counter read_rows update_rows delete_rows; do curl -fsS "$url/api/skills" | grep -q "\"name\":\"$role\""; done
curl -fsS "$url/api/agents" | grep -q '"role":"lead"'

echo "== a task goes through the lead and two sub-agents"
result=$(./bootagents/bootagents send lead "say hello, list three colors" 2>/dev/null)
echo "$result"
echo "$result" | grep -q "worker1 finished"
echo "$result" | grep -q "worker2 finished"

echo "smoke test passed"
