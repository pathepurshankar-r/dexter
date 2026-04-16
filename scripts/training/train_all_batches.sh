#!/bin/bash
# Master training script: Train ACT on all batches individually and combined
#
# This script automates the full training pipeline:
# 1. Train ACT on each individual batch (batch_001 through batch_008)
# 2. Train ACT on combined dataset (all 8 batches)
#
# Usage: ./train_all_batches.sh [--skip-individual] [--skip-combined]
#
# Note: batch_008 only has 2 episodes (interrupted collection), but is included for completeness

set -e

DATASET_ROOT="/home/sha/aic_datasets/dataset_v1_orientation"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$HOME/devel/ws_aic_dexter/src/dexter/outputs/training_logs"
mkdir -p ${LOG_DIR}

# Parse command-line arguments
SKIP_INDIVIDUAL=0
SKIP_COMBINED=0

for arg in "$@"; do
    case "$arg" in
        --skip-individual)
            SKIP_INDIVIDUAL=1
            ;;
        --skip-combined)
            SKIP_COMBINED=1
            ;;
    esac
done

# All 8 batches (including batch_008 which is partial)
BATCHES=(batch_001 batch_002 batch_003 batch_004 batch_005 batch_006 batch_007 batch_008)

echo "============================================"
echo "ACT Training Pipeline — All Batches"
echo "============================================"
echo "Dataset root: ${DATASET_ROOT}"
echo "Batches: ${BATCHES[@]}"
echo "Log directory: ${LOG_DIR}"
echo ""
echo "Training configuration:"
echo "  chunk_size=100 (5 seconds at 20 Hz)"
echo "  batch_size=16 (RTX 4070 limit)"
echo "  steps=100000 per batch"
echo "  steps=200000 for combined"
echo "  save_freq=10000"
echo "  eval_freq=10000"
echo "============================================"

# Train on each individual batch (unless --skip-individual)
if [ $SKIP_INDIVIDUAL -eq 0 ]; then
    echo ""
    echo "Phase 1: Individual batch training"
    echo "=================================="

    for batch in "${BATCHES[@]}"; do
        echo ""
        echo ">>> Training ACT on ${batch}..."
        echo ">>> Start time: $(date)"

        if ! ${SCRIPT_DIR}/train_act.sh ${batch} 2>&1 | tee ${LOG_DIR}/act_${batch}.log; then
            echo "ERROR: Training failed for ${batch}"
            exit 1
        fi

        echo ">>> Finished ${batch} at $(date)"
    done
fi

# Train on combined batches (unless --skip-combined)
if [ $SKIP_COMBINED -eq 0 ]; then
    echo ""
    echo "Phase 2: Combined dataset training"
    echo "===================================="
    echo ""
    echo ">>> Training ACT on combined dataset (all 8 batches)..."
    echo ">>> Start time: $(date)"

    cd ~/devel/ws_aic_dexter/src/dexter

    pixi run lerobot-train \
      --dataset.repo_id=local/combined_v1 \
      --dataset.root=${DATASET_ROOT} \
      --dataset.episodes='batch_001+batch_002+batch_003+batch_004+batch_005+batch_006+batch_007+batch_008' \
      --policy.type=act \
      --policy.chunk_size=100 \
      --policy.n_action_steps=100 \
      --output_dir=outputs/train/act_combined_v1 \
      --batch_size=16 \
      --steps=200000 \
      --log_freq=250 \
      --save_freq=25000 \
      --eval_freq=10000 \
      --policy.device=cuda \
      --seed=42 \
      --wandb.enable=false \
      2>&1 | tee ${LOG_DIR}/act_combined_v1.log

    echo ">>> Finished combined training at $(date)"
fi

echo ""
echo "============================================"
echo "All training runs complete!"
echo "============================================"
echo "Checkpoints saved under:"
echo "  /devel/ws_aic_dexter/src/dexter/outputs/train/"
echo ""
echo "Logs saved under:"
echo "  ${LOG_DIR}/"
echo ""
echo "Next steps:"
echo "  1. Launch TensorBoard: ./launch_tensorboard.sh"
echo "  2. Evaluate checkpoints with RunACTCustom.py"
echo "  3. Compare ACT vs SmolVLA performance"
echo "============================================"
