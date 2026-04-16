# ACT Training Guide for AIC Cable Insertion Challenge

## Table of Contents

1. [What is ACT?](#what-is-act)
2. [Our Implementation](#our-implementation)
3. [Why Delta Pose in TCP Frame?](#why-delta-pose-in-tcp-frame)
4. [Training Setup](#training-setup)
5. [Training Commands](#training-commands)
6. [Monitoring Training](#monitoring-training)
7. [Common Pitfalls & Debugging](#common-pitfalls--debugging)
8. [Performance Tuning](#performance-tuning)

---

## What is ACT?

### The Problem ACT Solves

Behavioral cloning (learning from demonstrations by predicting actions given observations) suffers from a critical flaw: **compounding errors**. Here's why:

```
Traditional BC Loop:
┌─────────────────────────────────────────────────────────────┐
│ Timestep 1: obs_1 → model → action_1                        │
│             Execute action_1 → slightly wrong next state     │
│ Timestep 2: obs_2 (shifted) → model → action_2              │
│             Execute action_2 → further from training data    │
│ Timestep 3: obs_3 (really shifted) → model → action_3       │
│             ... exponential drift ...                        │
└─────────────────────────────────────────────────────────────┘
```

For **precision tasks** like cable insertion (sub-millimeter accuracy needed), this is catastrophic. Small errors accumulate until the gripper is completely off-target.

### Action Chunking — The Solution

Instead of predicting **one action per timestep**, ACT predicts a **chunk of K future actions at once**:

```
ACT Chunking:
┌──────────────────────────────────────────────────────────────────┐
│ Timestep 1: obs_1 → model → [action_1, action_2, ..., action_K] │
│             Execute actions 1-K sequentially                     │
│ Timestep K+1: obs_{K+1} → model → [new_action_1, ..., new_K]    │
│              Execute new actions, etc.                           │
└──────────────────────────────────────────────────────────────────┘
```

**In our setup:** K=100, meaning 5 seconds of actions at 20 Hz. This reduces the number of sequential decision points from 500+ (full episode) to ~5 (number of chunks), drastically reducing compounding error.

### CVAE (Conditional Variational Autoencoder)

Real demonstrations are often **multimodal** — the same observation can lead to multiple valid actions:

```
Example: Insert cable from left vs right approach
Same observation (gripper 50mm away) → left insertion (valid)
                                    → right insertion (valid)
                                    → both should not average to "middle" (invalid!)
```

ACT uses a **CVAE** to handle this:

- **Training:** VAE encoder sees ground-truth action chunk → produces latent variable z → decoder learns to reconstruct actions
- **Inference:** z is sampled from standard normal prior N(0,1) → decoder generates plausible action variants

This prevents "mode averaging" where the model outputs the mean of multiple valid trajectories (which itself may be invalid).

### Transformer Architecture

ACT uses an **encoder-decoder transformer**:

```
┌──────────────────────────────────────────────────────────┐
│  ENCODER                                                  │
│  ┌─────────────────┐                                     │
│  │ Observation     │                                     │
│  │ - Images (3)    │─→ ResNet18 backbones               │
│  │ - State (32-dim)│─→ Embedding                        │
│  └─────────────────┘                                     │
│           ↓                                               │
│  ┌──────────────────┐                                    │
│  │ Encoder Layers   │─→ Contextual features             │
│  └──────────────────┘                                    │
│           ↓                                               │
│  DECODER                                                  │
│  ┌──────────────────┐                                    │
│  │ Latent z + ctx   │─→ Action Chunk Generator         │
│  │ (from CVAE)      │   [action_1, ..., action_100]    │
│  └──────────────────┘                                    │
└──────────────────────────────────────────────────────────┘
```

---

## Our Implementation

### Observation Space — 32-dim

```
observation.state (float32, shape [32]):
  [0-6]   tcp_pose: [x, y, z, qx, qy, qz, qw] in base_link frame
  [7-12]  tcp_velocity: [lin_x, lin_y, lin_z, ang_x, ang_y, ang_z]
  [13-18] tcp_error: [err_x, err_y, err_z, rx, ry, rz] (tracking error)
  [19-25] joint_positions: [j0, j1, j2, j3, j4, j5, j6] (j6 always 0)
  [26-28] compensated_force: [fx, fy, fz] in Newtons
  [29-31] compensated_torque: [tx, ty, tz] in N·m

observation.images: 3 cameras
  - left_camera   [256, 288, 3] AV1 video
  - center_camera [256, 288, 3] AV1 video
  - right_camera  [256, 288, 3] AV1 video
```

**Why force/torque?** They indicate contact phase transitions:
- **PRE_APPROACH:** No contact, force ≈ [0, 0, ~9.8] (gravity)
- **APPROACH:** Light contact, force ≈ [~0.5, ~0.5, ~15]
- **CORRECT:** Alignment, force varies with insertion angle
- **DESCEND:** Heavy contact, force grows (>20N is penalty)

The model learns to modulate insertion speed based on force feedback.

### Action Space — 7-dim Delta Pose in TCP Frame

```
action (float32, shape [7]):
  [0-2]   delta_position: [dx, dy, dz] in meters
  [3-6]   delta_orientation: [dqx, dqy, dqz, dqw] quaternion delta

Frame: gripper/tcp (current end-effector frame)
Magnitude: ~1 mm lateral, ~0.8 mm down per 50ms (20 Hz)
Semantics: Relative displacement, not absolute target
```

**Example inference step:**
```python
# Current TCP pose in base_link: [0.5, 0.2, 0.8, ...]
# Model predicts: [+0.0005, +0.0002, -0.0008, ...] (delta in TCP frame)
# Robot computes: new_tcp_pose = current_tcp_pose ⊕ delta (in TCP frame)
# Sends: MODE_POSITION targeting the new pose, frame='gripper/tcp'
```

---

## Why Delta Pose in TCP Frame?

### 1. Board-Position Invariance

The **insertion motion is the same regardless of where the board is**:

```
Scenario 1: Board at [0, 0, 0]
  Current TCP: [0.3, 0.1, 0.5]
  Predicted delta: [+1mm, 0, -3mm]
  → Same local motion at each step

Scenario 2: Board at [0.5, 0.5, 0]
  Current TCP: [0.8, 0.6, 0.5]
  Predicted delta: [+1mm, 0, -3mm]
  → Same relative motion still valid!
```

Absolute targets in `base_link` would require the model to learn a separate trajectory for every board position. Delta poses eliminate this.

### 2. ARM Configuration Invariance

The motion profile is independent of joint angles:

```
Arm Configuration A: [θ1, θ2, ..., θ6]
  Predicted delta in TCP frame: [+0.5mm, +0.2mm, -1mm, ...]

Arm Configuration B: [different angles]
  Same task → Same delta, automatically adapts to new IK solution
```

### 3. Small Magnitudes = Stable Training

Deltas are ≤1-2 mm per step. Normalisation is well-behaved:

```
Delta distribution:
  dx, dy: μ≈0, σ≈0.0005 (m)
  dz: μ≈-0.0004 (m) [downward bias during DESCEND]
  dq: μ≈[0,0,0,1], σ≈0.05

Normalization: (delta - μ) / σ → unit variance, stable gradients
```

Absolute poses in `base_link` would have much larger ranges and worse numerical stability.

### 4. Stiffness is Fixed

Unlike the reference RunACT.py (which includes stiffness in the action), our action space is pure motion:

```python
# OLD (RunACT.py): 13-dim action
action = [x_target, y_target, z_target, q_target(4), stiffness(6)]

# OURS (RunACTCustom.py): 7-dim action
action = [dx, dy, dz, dq(4)]
# Stiffness is controller parameter: [100, 100, 100, 50, 50, 50] (fixed)
```

Fixed stiffness:
- Prevents the model from varying impedance (which complicates force-based insertion detection)
- Simplifies training (fewer DOF to predict)
- Allows force feedback to directly drive insertion depth

---

## Training Setup

### Environment

```bash
# Ensure Pixi environment is active
cd ~/devel/ws_aic_dexter/src/dexter
pixi shell
source pixi_env_setup.sh

# GPU check
nvidia-smi  # RTX 4070, 16 GB VRAM
```

### Dataset Specification

**Location:** `/home/sha/aic_datasets/dataset_v1_orientation/`

**8 batches total:**
| Batch | Episodes | Frames | Notes |
|-------|----------|--------|-------|
| batch_001 | 25 | 12,598 | Baseline |
| batch_002 | 25 | 12,469 | Scene-randomised |
| batch_003 | 25 | 15,542 | Longer episodes |
| batch_004 | 25 | 12,399 | Scene-randomised |
| batch_005 | 25 | 12,396 | Scene-randomised |
| batch_006 | 25 | 12,476 | Scene-randomised |
| batch_007 | 25 | 12,415 | Scene-randomised |
| batch_008 | 2 | 983 | **Partial (interrupted), include in combined** |

**Total:** 175 episodes, ~90,000 frames

### Validate Dataset Before Training

```bash
# Check dataset integrity
cd ~/devel/ws_aic_dexter/src/dexter
pixi run python3 scripts/validate_dataset.py

# Expected output:
#   ✓ All batches show obs_dim=32, action_dim=7
#   ✓ Parquet files present and non-empty
#   ⚠ batch_008: Only 2 episodes (expected)
```

---

## Training Commands

### Single Batch Training

```bash
cd ~/devel/ws_aic_dexter/src/dexter/scripts/training

# Train ACT on batch_001
./train_act.sh batch_001

# Expected runtime: ~4-6 hours (100k steps on RTX 4070)
# Checkpoints saved every 10k steps
# Output: ~/devel/ws_aic_dexter/src/dexter/outputs/train/act_batch_001/
```

### Combined Multi-Batch Training

```bash
# Train ACT on all 8 batches combined
cd ~/devel/ws_aic_dexter/src/dexter/scripts/training
./train_all_batches.sh

# This will:
# 1. Train on each batch individually (8 × 4 hours)
# 2. Train on combined dataset (8 hours at 200k steps)
# Total: ~40 hours (can run overnight)

# Or skip individual batches:
./train_all_batches.sh --skip-individual  # Only combined training
```

### Multi-Task Training with SmolVLA

For handling multiple NIC ports in a single model:

```bash
# SmolVLA leverages the task string (e.g., "NIC_mount_0", "NIC_mount_1")
./train_smolvla.sh batch_001

# Hyperparameters for SmolVLA:
#   batch_size=8 (vs ACT's 16 — VLA models are larger)
#   steps=100000
#   Uses task conditioning to distinguish between targets
```

### Resume from Checkpoint

LeRobot doesn't natively support resuming, but you can:

```bash
# 1. Manually copy best checkpoint as starting point
# 2. Or re-run with more steps:
./train_act.sh batch_001 --steps=150000 --output_dir=outputs/train/act_batch_001_extended

# The model will be re-initialized but with more training
```

---

## Monitoring Training

### TensorBoard

```bash
cd ~/devel/ws_aic_dexter/src/dexter/scripts/training

# Launch TensorBoard
./launch_tensorboard.sh 6006

# Open browser: http://localhost:6006
# Monitor: loss, learning rate, action statistics
```

### Live Metrics

```bash
cd ~/devel/ws_aic_dexter/src/dexter/scripts/training

# Watch training progress
pixi run python3 monitor_training.py --interval=10

# Output:
#   [2026-04-16 14:23:45] Training Status:
#   ================================================================================
#     act_batch_001: step=10000 loss=0.0234 lr=0.0001
#     act_batch_002: step=5000 loss=0.0451 lr=0.0001
#   ================================================================================
```

### Log Files

Training logs are saved to:
```
outputs/training_logs/
├── act_batch_001.log
├── act_batch_002.log
├── ...
└── act_combined_v1.log
```

Check for errors:
```bash
tail -f outputs/training_logs/act_batch_001.log | grep -E "ERROR|Warning|loss"
```

---

## Common Pitfalls & Debugging

### 1. obs_dim Mismatch

**Problem:** Model expects 32, you build 26 (or vice versa)

```
TypeError: Input shape [batch, 26] doesn't match expected [batch, 32]
```

**Fix:** Verify in RunACTCustom.py:
```python
# Check state vector construction
state_np.shape  # Must be (32,)

# Verify normalization stats
self.state_mean.shape  # Must be (1, 32)
```

### 2. Action Frame Mismatch

**Problem:** Sending delta actions as absolute poses in `base_link` → robot jumps!

```python
# WRONG:
motion_update.target_pose = absolute_pose  # [0.5, 0.2, 0.8, ...]
motion_update.header.frame_id = "base_link"

# RIGHT:
motion_update.target_pose = delta_pose     # [+0.001, +0.0002, -0.0008, ...]
motion_update.header.frame_id = "gripper/tcp"
```

**Fix:** Check RunACTCustom.py line ~340:
```python
motion_update.header.frame_id = "gripper/tcp"  # ← Must be TCP frame
```

### 3. Normalisation Stats Mismatch

**Problem:** Using HuggingFace model's stats on your dataset (or vice versa)

```python
# During inference, input is normalized with wrong stats
normalized_state = (raw_state - wrong_mean) / wrong_std
# → Completely out of distribution → garbage predictions
```

**Fix:** Ensure checkpoint is from your dataset:
```bash
export ACT_CHECKPOINT_PATH=~/devel/ws_aic_dexter/src/dexter/outputs/train/act_combined_v1/checkpoints/100000
```

### 4. Image Preprocessing Mismatch

**Problem:** Images in wrong resolution, color space, or normalization

```python
# During training:
img = cv2.resize(img, (288, 256))  # HxW
img_normalized = (img / 255.0 - 0.5) / 0.2

# During inference (wrong):
img = cv2.resize(img, (256, 288))  # Different order!
img_normalized = (img / 255.0)  # Wrong normalization!
```

**Fix:** Match training preprocessing exactly:
- Resolution: **256×288** (height × width)
- Normalization: Use stats from checkpoint's `policy_preprocessor_*_normalizer.safetensors`

### 5. Force Spike on Contact

**Problem:** Z-force jumps to 20-40 N during DESCEND → model panics

```
PRE_APPROACH: force_z ≈ 9.8 N (gravity)
APPROACH:     force_z ≈ 12-15 N (light contact)
CORRECT:      force_z ≈ 15-20 N (alignment)
DESCEND:      force_z ≈ 20-40 N (insertion pressure)
DONE:         force_z ≈ 40-50 N (fully seated)
```

**Expected behavior:** Model should be trained to expect this and modulate insertion speed. If force > 40 N, halt.

**Debug:**
```bash
# Monitor force in real-time during evaluation
ros2 topic echo /observation | grep -A3 "wrist_wrench"
```

### 6. GPU Memory Error

**Problem:** `CUDA out of memory`

```
RuntimeError: CUDA out of memory. Tried to allocate 512.00 MiB
```

**Fix:**
- Current: `batch_size=16` (safe for RTX 4070)
- If OOM: Reduce to `batch_size=8`
- If still OOM: Reduce to `batch_size=4` (very slow training)

```bash
./train_act.sh batch_001 --batch_size=8
```

### 7. batch_008 Is Partial

**Problem:** Only 2 episodes (interrupted collection)

```
batch_008: 2 episodes, 983 frames (⚠ warning)
```

**Decision:** Include it in training (minor data, could help with diversity) or exclude it:

```bash
# To exclude batch_008:
./train_all_batches.sh --skip-combined
# Then manually run combined without batch_008:
pixi run lerobot-train \
  --dataset.root=/home/sha/aic_datasets/dataset_v1_orientation \
  --dataset.episodes='batch_001+batch_002+batch_003+batch_004+batch_005+batch_006+batch_007' \
  # ... rest of args
```

---

## Performance Tuning

### Batch Size vs Memory vs Speed

| batch_size | VRAM Usage | Iter Time | Recommended |
|------------|-----------|-----------|-------------|
| 4 | 6 GB | ~200ms | Too slow |
| 8 | 10 GB | ~100ms | Safe, slower |
| 16 | 14 GB | ~50ms | **Recommended for RTX 4070** |
| 32 | OOM | — | Not available |

### Steps vs Convergence

For **25-episode batches** (~12k frames):

```
steps=50000   → ~4 epochs   → underfitting (loss plateaus early)
steps=100000  → ~8 epochs   → good convergence ✓
steps=200000  → ~16 epochs  → diminishing returns
steps=500000  → ~40 epochs  → severe overfitting to demos
```

### Learning Rate Schedule

LeRobot defaults:
```python
initial_lr = 1e-4
# Decays with cosine schedule over total_steps
# At step 100k: lr ≈ 1e-5
```

You can override:
```bash
./train_act.sh batch_001 --learning_rate=5e-5
```

### Chunk Size vs Re-Query Frequency

Our setup:
```
chunk_size = 100 (5 seconds of actions)
n_action_steps = 100 (execute all before re-query)
→ Re-query every 5 seconds
→ Minimal temporal ensembling overhead
```

Alternative (tighter control, more expensive):
```bash
./train_act.sh batch_001 --policy.chunk_size=50 --policy.n_action_steps=50
→ Re-query every 2.5 seconds
→ More responsive but more inference calls
```

---

## Next Steps

1. **Start Training:**
   ```bash
   cd ~/devel/ws_aic_dexter/src/dexter/scripts/training
   ./train_all_batches.sh  # 40-hour run
   ```

2. **Monitor Progress:**
   ```bash
   ./launch_tensorboard.sh &
   pixi run python3 monitor_training.py
   ```

3. **Evaluate Best Checkpoint:**
   See `ACT_Evaluation_Guide.md`

4. **Compare with SmolVLA:**
   ```bash
   ./train_smolvla.sh batch_001  # For multi-task comparison
   ```
