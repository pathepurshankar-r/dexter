#!/bin/bash
# SmolVLA (Small Vision Language Model for Action) training script
#
# SmolVLA is a language-conditioned policy that can handle multiple tasks (NIC ports).
# Use this for multi-task learning across different cable insertion targets.
#
# Usage: ./train_smolvla.sh <batch_name> [additional_args...]
# Example: ./train_smolvla.sh batch_001
# Example: ./train_smolvla.sh combined --steps=200000

set -e

DATASET_ROOT="/home/sha/aic_datasets/dataset_v1_orientation"
BATCH_NAME="${1:-batch_001}"
EXTRA_ARGS="${@:2}"

echo "=========================================="
echo "SmolVLA Training Configuration"
echo "=========================================="
echo "Batch name: ${BATCH_NAME}"
echo "Dataset root: ${DATASET_ROOT}"
echo "Extra args: ${EXTRA_ARGS}"
echo ""
echo "Note: SmolVLA uses batch_size=8 (vs ACT's 16) due to larger model size"
echo "=========================================="

# Change to AIC workspace
cd /devel/ws_aic_dexter/src/dexter

# Run LeRobot training with SmolVLA policy
pixi run lerobot-train \
  --dataset.repo_id=local/${BATCH_NAME} \
  --dataset.root=${DATASET_ROOT}/${BATCH_NAME} \
  --policy.type=smolvla \
  --policy.repo_id=local/smolvla-${BATCH_NAME} \
  --output_dir=outputs/train/smolvla_${BATCH_NAME} \
  --batch_size=8 \
  --steps=100000 \
  --log_freq=250 \
  --save_freq=10000 \
  --eval_freq=10000 \
  --policy.device=cuda \
  --seed=42 \
  ${EXTRA_ARGS}

echo "SmolVLA training completed!"
