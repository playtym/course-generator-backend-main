"""
Run benchmark for a single architecture with specified model.

Usage:
    python run_benchmark.py v1_agentic anthropic/claude-haiku-4-5
"""

import asyncio
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from content_experiments.llm_judge import judge_content


def get_git_hash():
    """Get current git commit hash."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            cwd=Path(__file__).parent.parent
        )
        return result.stdout.strip() if result.returncode == 0 else "unknown"
    except:
        return "unknown"


async def run_benchmark(architecture: str, model: str):
    """
    Run benchmark for specified architecture and model.

    Args:
        architecture: Architecture name (e.g., 'v1_agentic')
        model: OpenRouter model name (e.g., 'anthropic/claude-haiku-4-5')
    """

    print(f"\n{'='*70}")
    print(f"BENCHMARK: {architecture} with {model}")
    print(f"{'='*70}\n")

    # Load test inputs
    test_inputs_path = Path(__file__).parent / "test_inputs" / "sub_blocks.json"
    with open(test_inputs_path) as f:
        test_cases = json.load(f)

    # Import architecture
    arch_module_name = f"sub_block_{architecture}"
    arch_path = Path(__file__).parent / "architectures" / f"{arch_module_name}.py"

    if not arch_path.exists():
        print(f"Error: Architecture file not found: {arch_path}")
        sys.exit(1)

    # Dynamic import
    import importlib.util
    spec = importlib.util.spec_from_file_location(arch_module_name, arch_path)
    arch_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(arch_module)

    # Get generate function
    generate_func = arch_module.generate_sub_block_with_agent

    results = []

    for i, test_case in enumerate(test_cases, 1):
        print(f"\n{'='*70}")
        print(f"Test Case {i}/{len(test_cases)}: {test_case['sub_block_title']}")
        print(f"{'='*70}\n")

        # Run generation
        start_time = time.time()

        try:
            result = await generate_func(
                sub_block_title=test_case["sub_block_title"],
                course_context=test_case["course_context"],
                block_context=test_case["block_context"],
                model=model
            )

            latency = time.time() - start_time

            content = result["content"]
            total_tokens = result.get("total_tokens", 0)

            print(f"\n{'='*70}")
            print("GENERATED CONTENT")
            print(f"{'='*70}")
            print(content)
            print(f"{'='*70}\n")

            # Save content to file
            outputs_dir = Path(__file__).parent / "outputs"
            outputs_dir.mkdir(exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            content_file = outputs_dir / f"{timestamp}_{architecture}_{test_case['id']}.md"
            with open(content_file, "w") as f:
                f.write(f"# {test_case['sub_block_title']}\n\n")
                f.write(f"**Architecture:** {architecture}\n")
                f.write(f"**Model:** {model}\n")
                f.write(f"**Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
                f.write("---\n\n")
                f.write(content)
            print(f"✓ Content saved to: {content_file}")

            print("Generation Stats:")
            print(f"  Latency: {latency:.2f}s")
            print(f"  Total tokens: {total_tokens}")
            print(f"  Content length: {len(content)} chars")
            print(f"  Visuals used: {result.get('visual_count', 0)}")
            print(f"  Searches: {result.get('search_count', 0)}")

            # LLM judge evaluation
            print(f"\n{'='*70}")
            print("Running LLM judge evaluation...")
            print(f"{'='*70}")

            llm_scores = judge_content(
                content=content,
                sub_block_title=test_case["sub_block_title"],
                is_technical=test_case["course_context"]["is_technical"]
            )

            print("\nLLM Judge Scores:")
            print(f"  Pedagogical clarity: {llm_scores['pedagogical_clarity']}/5")
            print(f"  Example quality: {llm_scores['example_quality']}/5")
            print(f"  Flow/coherence: {llm_scores['flow_coherence']}/5")
            print(f"  Visual integration: {llm_scores['visual_integration']}/5")
            if llm_scores.get('code_explanability') is not None:
                print(f"  Code explanability: {llm_scores['code_explanability']}/5")
            print(f"\nReasoning: {llm_scores['reasoning']}")

            # Store result
            results.append({
                "test_id": test_case["id"],
                "sub_block_title": test_case["sub_block_title"],
                "latency": round(latency, 2),
                "total_tokens": total_tokens,
                "content_length": len(content),
                "visual_count": result.get("visual_count", 0),
                "search_count": result.get("search_count", 0),
                "llm_scores": llm_scores
            })

        except Exception as e:
            print(f"\nError generating content: {e}")
            import traceback
            traceback.print_exc()
            results.append({
                "test_id": test_case["id"],
                "sub_block_title": test_case["sub_block_title"],
                "error": str(e)
            })

    # Calculate summary stats
    successful_runs = [r for r in results if "error" not in r]

    if not successful_runs:
        print("\n✗ No successful runs to summarize.")
        return

    avg_latency = sum(r["latency"] for r in successful_runs) / len(successful_runs)
    total_tokens = sum(r["total_tokens"] for r in successful_runs)

    # Average LLM scores
    avg_pedagogical = sum(r["llm_scores"]["pedagogical_clarity"] for r in successful_runs) / len(successful_runs)
    avg_example = sum(r["llm_scores"]["example_quality"] for r in successful_runs) / len(successful_runs)
    avg_flow = sum(r["llm_scores"]["flow_coherence"] for r in successful_runs) / len(successful_runs)
    avg_visual = sum(r["llm_scores"]["visual_integration"] for r in successful_runs) / len(successful_runs)

    code_scores = [r["llm_scores"].get("code_explanability") for r in successful_runs if r["llm_scores"].get("code_explanability") is not None]
    avg_code = sum(code_scores) / len(code_scores) if code_scores else None

    # Get git hash
    git_hash = get_git_hash()

    # Prompt for optional human score
    print(f"\n{'='*70}")
    print("HUMAN EVALUATION (OPTIONAL)")
    print(f"{'='*70}")
    print("Would you like to add a human quality score? (y/n)")
    response = input("> ").strip().lower()

    human_score = None
    if response == 'y':
        while True:
            try:
                score_input = input("Enter your score (1-5): ").strip()
                score = float(score_input)
                if 1 <= score <= 5:
                    human_score = score
                    break
                else:
                    print("Please enter a number between 1 and 5.")
            except ValueError:
                print("Please enter a valid number.")

    # Append to results.md
    results_file = Path(__file__).parent / "results.md"

    # Create file with header if it doesn't exist
    if not results_file.exists():
        with open(results_file, "w") as f:
            f.write("# Content Generation Benchmark Results\n\n")
            f.write("| Timestamp | Architecture | Model | Latency(s) | Tokens | Pedagogical | Example | Flow | Visual | Code | Human | Git Hash |\n")
            f.write("|-----------|--------------|-------|------------|--------|-------------|---------|------|--------|------|-------|----------|\n")

    # Append results
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    code_str = f"{avg_code:.1f}" if avg_code else "N/A"
    human_str = f"{human_score:.1f}" if human_score else "N/A"

    with open(results_file, "a") as f:
        f.write(f"| {timestamp} | {architecture} | {model} | {avg_latency:.1f} | {total_tokens} | {avg_pedagogical:.1f} | {avg_example:.1f} | {avg_flow:.1f} | {avg_visual:.1f} | {code_str} | {human_str} | {git_hash} |\n")

    print(f"\n{'='*70}")
    print("✓ BENCHMARK COMPLETE")
    print(f"{'='*70}")
    print(f"\nResults appended to: {results_file}")
    print("\nSummary:")
    print(f"  Avg latency: {avg_latency:.1f}s")
    print(f"  Total tokens: {total_tokens}")
    print(f"  LLM scores: Pedagogical={avg_pedagogical:.1f}, Example={avg_example:.1f}, Flow={avg_flow:.1f}, Visual={avg_visual:.1f}, Code={code_str}")
    print(f"  Human score: {human_str}")
    print(f"  Git hash: {git_hash}")
    print(f"\n{'='*70}\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python run_benchmark.py <architecture> <model>")
        print("\nExample:")
        print("  python run_benchmark.py v1_agentic anthropic/claude-haiku-4-5")
        sys.exit(1)

    architecture = sys.argv[1]
    model = sys.argv[2]

    asyncio.run(run_benchmark(architecture, model))
