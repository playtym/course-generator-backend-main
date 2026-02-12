# Content Generation Experiments

## Rationale

### Why We're Doing This
The current agentic architecture (`sub_block_agent_v1_agentic.py`) produces good quality content but is **slow** due to:
1. Sequential tool execution (each web_search/visual = 1 LLM round trip)
2. Multiple agent iterations even for simple sub-blocks
3. Per-iteration LLM calls that add latency

**Goal:** Find the optimal balance between **quality, speed, and cost** by testing different architectures and models.

### What We're Testing
- **Architectures:** Different content generation approaches (agentic loops, 2-pass, single-shot, etc.)
- **Models:** Various LLMs via OpenRouter (haiku, sonnet, gpt-4o, etc.)
- **Metrics:** Quality (LLM-as-judge), latency, token usage, cost

### Why This Structure
- **Simple:** Each architecture = 1 Python file. Change model via config/env.
- **Isolated:** Keep experiments separate from production code.
- **Trackable:** Single `results.md` table shows all runs over time.
- **Human-editable:** Test cases in JSON, results in Markdown (easy to review/compare).

---

## Directory Structure

```
content_experiments/
├── architectures/
│   ├── sub_block_v1_agentic.py      # Current agentic loop (baseline)
│   ├── sub_block_v2_twopass.py      # 2-pass: content → polish
│   └── sub_block_v3_singleshot.py   # Single LLM call (no loops)
├── test_inputs/
│   └── sub_blocks.json              # Human-editable test cases (from DB)
├── run_benchmark.py                 # Run ONE architecture with specified model
├── llm_judge.py                     # Quality scoring (LLM-as-judge)
├── results.md                       # APPEND-ONLY table of all benchmark runs
└── README.md                        # This file
```

---

## Workflow

### 1. Set Up Test Cases (One-Time)
```bash
# Export real course data from database
python export_db_cases.py  # (to be created)

# Manually edit test_inputs/sub_blocks.json to curate test cases
```

### 2. Run a Benchmark
```bash
# Test v1_agentic with GPT-4o
python run_benchmark.py --arch v1_agentic --model gpt-4o

# Test v2_twopass with Haiku
python run_benchmark.py --arch v2_twopass --model claude-haiku-4-5

# Results automatically appended to results.md
```

### 3. Review Results
Open `results.md` to see comparison table across all runs.

---

## Results Format

`results.md` is an **append-only** table:

```markdown
# Content Generation Benchmark Results

| Timestamp | Architecture | Model | Avg Quality | Avg Latency(s) | Avg Tokens | Cost($) | Git Hash | Notes |
|-----------|--------------|-------|-------------|----------------|------------|---------|----------|-------|
| 2024-12-04 14:30 | v1_agentic | gpt-4o | 4.2/5 | 15.2 | 5200 | $0.20 | abc123 | baseline |
| 2024-12-04 14:45 | v2_twopass | haiku-4.5 | 4.5/5 | 8.1 | 3800 | $0.12 | abc123 | faster! |
| 2024-12-04 15:00 | v1_agentic | haiku-4.5 | 3.9/5 | 12.3 | 4100 | $0.08 | abc123 | cheaper but lower quality |
```

---

## Test Inputs Format

`test_inputs/sub_blocks.json` - Human-editable test cases:

```json
[
  {
    "id": "neuron_basics",
    "sub_block_title": "What is a Neuron?",
    "course_context": {
      "topic": "Neural Networks Fundamentals",
      "user_level": "beginner",
      "intent": "understand deep learning basics",
      "is_technical": true,
      "user_responses": ["Understand the fundamentals", "Build simple neural networks"],
      "questions": ["What do you want to learn?", "What will you build?"]
    },
    "block_context": {
      "block_title": "Neural Network Basics",
      "block_description": "Introduction to fundamental concepts"
    },
    "notes": "Technical topic, should use mermaid diagrams"
  },
  {
    "id": "tennis_backhand",
    "sub_block_title": "Backhand Fundamentals",
    "course_context": {
      "topic": "Tennis Stroke Techniques",
      "user_level": "beginner",
      "intent": "improve tennis game",
      "is_technical": false,
      "user_responses": ["Improve strokes", "Learn proper form"],
      "questions": ["What do you want to improve?", "What's your focus?"]
    },
    "block_context": {
      "block_title": "Essential Tennis Strokes",
      "block_description": "Learn fundamental strokes"
    },
    "notes": "Non-technical, should use photo search"
  }
]
```

**How to Edit:**
1. Export cases from DB (or manually create)
2. Edit JSON directly - add/remove/modify test cases
3. All benchmarks use this canonical set for consistency

---

## Quality Metrics

### LLM-as-Judge Scoring
Each generated content scored 1-5 on:
- **Pedagogical clarity** - Beginner-friendly explanations
- **Example quality** - Practical, relevant examples
- **Flow/coherence** - Logical progression
- **Visual integration** - Do visuals add value?

Returns: `{"overall_score": 4.2, "breakdown": {...}, "reasoning": "..."}`

### Automated Checks
- Content length (100-2000 chars reasonable)
- Structure compliance (headers, code blocks if technical)
- Visual count (within limits)
- Keyword coverage

---

## Architecture Development

### Adding a New Architecture
1. Create `architectures/sub_block_vX_name.py`
2. Implement `async def generate_content(sub_block_data, model)` function
3. Run benchmark: `python run_benchmark.py --arch vX_name --model MODEL`
4. Compare results in `results.md`

### Model Selection
Configure via environment variable or command-line arg:
- `claude-haiku-4-5` - Fast, cheap
- `claude-sonnet-4` - Balanced
- `gpt-4o` - High quality, expensive
- Any OpenRouter model

---

## Versioning & Reproducibility

### Git Hash Tracking
Each benchmark run captures git commit hash. If code changes between runs, hash changes → you know results aren't comparable.

### Comparison Guidelines
- Only compare runs with **same git hash** for fair evaluation
- Only compare runs with **same test_inputs** (don't change test cases mid-experiment)
- Run each config **3-5 times** to account for LLM variance

---

## Design Decisions

### Why Append-Only results.md?
- Simple: No database needed
- Transparent: See all historical runs
- Git-friendly: Track evolution over time
- Human-readable: Easy to scan and compare

### Why Separate Architecture Files?
- Clear isolation of different approaches
- Easy to develop/test independently
- Can delete failed experiments cleanly
- Copy winning architecture back to main codebase

### Why JSON Test Inputs?
- Database exports are noisy - manual curation ensures quality
- Version controlled
- Easy to add edge cases
- Human-readable and editable

---

## Next Steps

1. ✅ Create folder structure
2. ⏳ Copy `sub_block_agent_v1_agentic.py` → `architectures/sub_block_v1_agentic.py`
3. ⏳ Create `test_inputs/sub_blocks.json` with sample cases
4. ⏳ Implement `run_benchmark.py`
5. ⏳ Implement `llm_judge.py`
6. ⏳ Initialize `results.md`
7. ⏳ Run first baseline benchmark
8. ⏳ Develop v2 (2-pass architecture)
9. ⏳ Compare and iterate

---

## Notes

- Don't commit generated content outputs (add to `.gitignore`)
- DO commit `results.md` to track progress
- Keep test cases stable during comparison phase
- Archive old architectures that don't perform well
