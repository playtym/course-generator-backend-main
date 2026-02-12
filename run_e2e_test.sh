#!/bin/bash

# Run the End-to-End flow test and capture logs
echo "Running E2E Validation..."
mkdir -p tests/logs

# Run pytest with streaming output, but don't fail immediately on error 
# so we can see the logs generated.
python3.11 -m pytest tests/test_e2e_flow.py -v -s

echo ""
echo "================================================================"
echo "✅ Test Run Complete"
echo "📂 detailed LLM logs are in: tests/logs/"
echo "   (Sort by date to see the latest)"
echo "================================================================"
