"""
Benchmark script to compare v1 (sync visuals) vs v2 (async visuals).

Tests:
1. Speed: Time to generate content
2. Quality: Content length, coherence, visual integration

Usage:
    python -m tests.benchmark_sub_block_agents
"""

import asyncio
import os
import sys
import time
from datetime import datetime

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Import both versions
from sub_block_agent_v1_agentic import generate_sub_block_with_agent as generate_v1
from sub_block_agent_v2 import generate_sub_block_with_agent as generate_v2

# Test cases
TEST_CASES = [
    {
        "name": "React Hooks - Technical",
        "sub_block_title": "useState - Managing Component State",
        "course_context": {
            "topic": "React Hooks Fundamentals",
            "user_level": "Intermediate Developer",
            "intent": "Learn how to use React hooks effectively",
            "is_technical": True
        },
        "block_context": {
            "block_number": 1,
            "block_title": "Core React Hooks",
            "block_preview": "Master useState and useEffect hooks"
        }
    },
    {
        "name": "Python Decorators - Technical",
        "sub_block_title": "Writing Custom Decorators",
        "course_context": {
            "topic": "Python Decorators Deep Dive",
            "user_level": "Advanced",
            "intent": "Master decorator patterns",
            "is_technical": True
        },
        "block_context": {
            "block_number": 2,
            "block_title": "Advanced Decorator Patterns",
            "block_preview": "Create reusable decorators for validation and logging"
        }
    }
]


async def benchmark_agent(version_name: str, generate_fn, test_case: dict):
    """Run a single benchmark for one agent version."""

    print(f"\n{'='*80}")
    print(f"BENCHMARKING: {version_name} - {test_case['name']}")
    print(f"{'='*80}\n")

    start_time = time.time()

    try:
        result = await generate_fn(
            sub_block_title=test_case["sub_block_title"],
            course_context=test_case["course_context"],
            block_context=test_case["block_context"]
        )

        end_time = time.time()
        duration = end_time - start_time

        # Analyze results
        content = result.get("content", "")
        visual_count = result.get("visual_count", 0)
        visuals = result.get("visuals", [])

        # Wait a bit for async visuals to complete (v2 only)
        if version_name == "V2":
            print("\n[Waiting 30s for async visuals to complete...]")
            await asyncio.sleep(30)

            # Check how many visuals actually generated
            generated_count = sum(1 for v in visuals if v.get("generated", False))
            print(f"[Async visuals completed: {generated_count}/{visual_count}]")

        return {
            "version": version_name,
            "test_case": test_case["name"],
            "duration_seconds": round(duration, 2),
            "content_length": len(content),
            "visual_count": visual_count,
            "success": True,
            "content": content,
            "visuals": visuals
        }

    except Exception as e:
        end_time = time.time()
        duration = end_time - start_time

        return {
            "version": version_name,
            "test_case": test_case["name"],
            "duration_seconds": round(duration, 2),
            "success": False,
            "error": str(e)
        }


async def run_benchmarks():
    """Run all benchmarks and compare results."""

    print("\n" + "="*80)
    print("SUB-BLOCK AGENT BENCHMARK: V1 (Sync) vs V2 (Async Visuals)")
    print("="*80)

    all_results = []

    for test_case in TEST_CASES:
        # Test V1
        result_v1 = await benchmark_agent("V1 (Sync Visuals)", generate_v1, test_case)
        all_results.append(result_v1)

        # Wait between tests
        await asyncio.sleep(5)

        # Test V2
        result_v2 = await benchmark_agent("V2 (Async Visuals)", generate_v2, test_case)
        all_results.append(result_v2)

        # Wait between test cases
        await asyncio.sleep(5)

    # Print comparison
    print("\n" + "="*80)
    print("BENCHMARK RESULTS SUMMARY")
    print("="*80 + "\n")

    print(f"{'Test Case':<30} {'Version':<20} {'Time (s)':<12} {'Content':<12} {'Visuals':<10} {'Status'}")
    print("-" * 100)

    for result in all_results:
        status = "✓ OK" if result["success"] else "✗ FAIL"
        content_len = f"{result.get('content_length', 0)} chars" if result["success"] else "N/A"
        visual_count = result.get("visual_count", 0) if result["success"] else "N/A"

        print(f"{result['test_case']:<30} {result['version']:<20} {result['duration_seconds']:<12} {content_len:<12} {visual_count:<10} {status}")

    # Calculate averages
    v1_times = [r["duration_seconds"] for r in all_results if r["version"].startswith("V1") and r["success"]]
    v2_times = [r["duration_seconds"] for r in all_results if r["version"].startswith("V2") and r["success"]]

    if v1_times and v2_times:
        v1_avg = sum(v1_times) / len(v1_times)
        v2_avg = sum(v2_times) / len(v2_times)
        speedup = ((v1_avg - v2_avg) / v1_avg) * 100

        print("\n" + "-" * 100)
        print(f"\nV1 Average Time: {v1_avg:.2f}s")
        print(f"V2 Average Time: {v2_avg:.2f}s")
        print(f"Speedup: {speedup:.1f}% {'faster' if speedup > 0 else 'slower'}")

    # Save detailed results
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_file = f"tests/benchmark_results_{timestamp}.json"

    import json
    with open(output_file, "w") as f:
        json.dump(all_results, f, indent=2)

    print(f"\nDetailed results saved to: {output_file}")

    # Save markdown outputs for easy comparison
    markdown_dir = "tests/sub-block-markdowns"
    os.makedirs(markdown_dir, exist_ok=True)

    for result in all_results:
        if result["success"] and "content" in result:
            # Create filename: version_testcase_timestamp.md
            version_slug = "v1" if result["version"].startswith("V1") else "v2"
            test_slug = result["test_case"].lower().replace(" - ", "_").replace(" ", "_")
            filename = f"{version_slug}_{test_slug}_{timestamp}.md"
            filepath = os.path.join(markdown_dir, filename)

            with open(filepath, "w") as f:
                f.write(result["content"])

            print(f"Saved markdown: {filepath}")

    print("\n" + "="*80 + "\n")


if __name__ == "__main__":
    asyncio.run(run_benchmarks())
