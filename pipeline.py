"""
Command-line entry point for the research pipeline.

For the web interface, run: flask --app app run
"""

import logging

from logging_config import enable_langsmith_tracing, setup_logging

setup_logging()
enable_langsmith_tracing()

from agents import research_graph

logger = logging.getLogger("research_pipeline.cli")


def run_research_pipeline(topic: str) -> dict:
    topic = topic.strip()
    if not topic:
        raise ValueError("A research topic is required.")

    print("\n" + "=" * 60)
    print(f"Running research pipeline for: {topic}")
    print("=" * 60)

    final_state = None
    for step_state in research_graph.stream(
        {"topic": topic, "revision_count": 0}, stream_mode="values"
    ):
        final_state = step_state
        if step_state.get("log"):
            print(f"  > {step_state['log'][-1]}")

    if final_state is None or "final_report" not in final_state:
        raise RuntimeError("Pipeline finished without producing a final report.")

    print("\n" + "-" * 60)
    print("FINAL REPORT")
    print("-" * 60)
    print(final_state["final_report"])

    print("\n" + "-" * 60)
    print("CRITIC FEEDBACK")
    print("-" * 60)
    print(final_state.get("critique", "N/A"))

    return final_state


if __name__ == "__main__":
    user_topic = input("\nEnter a research topic: ")
    run_research_pipeline(user_topic)
