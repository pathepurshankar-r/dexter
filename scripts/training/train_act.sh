#!/bin/bash
# ACT (Action Chunking with Transformers) training script for AIC cable insertion task
#
# Usage: ./train_act.sh <batch_name> [additional_args...]
# Example: ./train_act.sh batch_001
# Example: ./train_act.sh combined --steps=200000

set -e

DATASET_ROOT="/home/sha/aic_datasets/dataset_v1_orientation"
BATCH_NAME="${1:-batch_001}"
EXTRA_ARGS="${@:2}"

echo "=========================================="
echo "ACT Training Configuration"
echo "=========================================="
echo "Batch name: ${BATCH_NAME}"
echo "Dataset root: ${DATASET_ROOT}"
echo "Extra args: ${EXTRA_ARGS}"
echo "=========================================="

# Change to AIC workspace (where LeRobot is available)
cd ~/devel/ws_aic_dexter/src/dexter

# Run LeRobot training
pixi run lerobot-train \
  --dataset.repo_id=local/${BATCH_NAME} \
  --dataset.root=${DATASET_ROOT}/${BATCH_NAME} \
  --policy.type=act \
  --policy.repo_id=local/act-${BATCH_NAME} \
  --policy.chunk_size=100 \
  --policy.n_action_steps=100 \
  --output_dir=outputs/train/act_${BATCH_NAME} \
  --batch_size=16 \
  --steps=100000 \
  --log_freq=250 \
  --save_freq=10000 \
  --eval_freq=10000 \
  --policy.device=cuda \
  --seed=42 \
  ${EXTRA_ARGS}

echo "Training completed!"
