#!/usr/bin/env python3
"""
Training monitor script for ACT models.

This script monitors training progress by watching TensorBoard event files
and printing live summaries of training metrics.

Usage: python3 monitor_training.py [--logdir=<path>] [--interval=<seconds>]
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Tuple

try:
    from tensorboard.backend.event_processing.event_file_loader import EventFileLoader
except ImportError:
    print("Warning: tensorboard not installed. Install with: pip install tensorboard")
    EventFileLoader = None


def find_event_files(log_dir: Path) -> Dict[str, list]:
    """Find all TensorBoard event files organized by training run."""
    event_files = {}

    for run_dir in sorted(log_dir.iterdir()):
        if not run_dir.is_dir():
            continue

        run_name = run_dir.name
        events = sorted(run_dir.glob("events.out.tfevents.*"))

        if events:
            event_files[run_name] = events

    return event_files


def extract_metrics_from_events(event_file: Path) -> Dict[str, Tuple[int, float]]:
    """Extract latest scalars from a TensorBoard event file."""
    metrics = {}

    if EventFileLoader is None:
        return metrics

    try:
        loader = EventFileLoader(str(event_file))
        for event in loader.Load():
            if event.summary.value:
                for value in event.summary.value:
                    tag = value.tag
                    if value.HasField("simple_value"):
                        metrics[tag] = (event.step, value.simple_value)
    except Exception as e:
        print(f"Warning: Could not parse {event_file}: {e}")

    return metrics


def print_summary(run_name: str, metrics: Dict[str, Tuple[int, float]]) -> None:
    """Print a formatted summary of training metrics."""
    if not metrics:
        print(f"  {run_name}: No metrics found yet")
        return

    # Extract key metrics
    step = 0
    loss = None
    learning_rate = None
    best_loss = None

    for tag, (s, value) in metrics.items():
        if "loss" in tag.lower() and loss is None:
            loss = value
            step = max(step, s)
        elif "learning_rate" in tag.lower() and learning_rate is None:
            learning_rate = value
        elif "best" in tag.lower() and loss is None:
            best_loss = value

    # Print summary
    summary = f"  {run_name}:"
    if step > 0:
        summary += f" step={step}"
    if loss is not None:
        summary += f" loss={loss:.4f}"
    if learning_rate is not None:
        summary += f" lr={learning_rate:.6f}"
    if best_loss is not None:
        summary += f" best_loss={best_loss:.4f}"

    if step == 0 and loss is None:
        summary += " (no scalars yet)"

    print(summary)


def monitor_training(log_dir: Path, interval: int = 10, watch_time: int = 0) -> None:
    """Monitor training runs in real-time."""
    print(f"Monitoring training runs in: {log_dir}")
    print(f"Update interval: {interval}s")

    if watch_time > 0:
        print(f"Will monitor for {watch_time}s")
    else:
        print("Press Ctrl+C to stop\n")

    start_time = time.time()

    try:
        while True:
            # Clear screen (optional)
            # os.system('clear' if os.name == 'posix' else 'cls')

            print(f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Training Status:")
            print("=" * 80)

            event_files = find_event_files(log_dir)

            if not event_files:
                print("No training runs found yet")
            else:
                for run_name in sorted(event_files.keys()):
                    # Get latest metrics from all event files
                    all_metrics = {}
                    for event_file in event_files[run_name]:
                        metrics = extract_metrics_from_events(event_file)
                        all_metrics.update(metrics)

                    print_summary(run_name, all_metrics)

            print("=" * 80)

            # Check timeout
            if watch_time > 0 and (time.time() - start_time) > watch_time:
                print("\nMonitoring time limit reached")
                break

            time.sleep(interval)

    except KeyboardInterrupt:
        print("\n\nMonitoring stopped")
        sys.exit(0)


def main():
    parser = argparse.ArgumentParser(
        description="Monitor ACT training progress from TensorBoard events"
    )
    # Expand home directory in default path
    default_logdir = os.path.expanduser("~/devel/ws_aic_dexter/src/dexter/outputs/train")
    parser.add_argument(
        "--logdir",
        type=str,
        default=default_logdir,
        help="Training log directory (default: outputs/train)",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=10,
        help="Update interval in seconds (default: 10)",
    )
    parser.add_argument(
        "--watch-time",
        type=int,
        default=0,
        help="How long to monitor for in seconds (default: unlimited)",
    )

    args = parser.parse_args()

    log_dir = Path(args.logdir)
    if not log_dir.exists():
        print(f"Error: Log directory not found: {log_dir}")
        sys.exit(1)

    monitor_training(log_dir, interval=args.interval, watch_time=args.watch_time)


if __name__ == "__main__":
    main()
