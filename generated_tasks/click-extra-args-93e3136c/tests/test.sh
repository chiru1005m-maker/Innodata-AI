#!/bin/bash
mkdir -p /logs/verifier
cp "$(dirname "$0")/test_outputs.py" /app/test_outputs.py
cd /app
pytest test_outputs.py tests/test_commands.py tests/test_arguments.py -v
if [ $? -eq 0 ]; then
  echo "1" > /logs/verifier/reward.txt
else
  echo "0" > /logs/verifier/reward.txt
fi
