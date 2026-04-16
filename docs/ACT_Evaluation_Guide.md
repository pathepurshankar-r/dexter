# ACT Evaluation Guide for AIC Cable Insertion Challenge

## Table of Contents

1. [Evaluation Environment Setup](#evaluation-environment-setup)
2. [Running Your Custom ACT Policy](#running-your-custom-act-policy)
3. [Testing Different Checkpoints](#testing-different-checkpoints)
4. [Comparing Policy Performance](#comparing-policy-performance)
5. [Scoring Breakdown](#scoring-breakdown)
6. [Debugging Failed Evaluations](#debugging-failed-evaluations)
7. [Recording and Analysis](#recording-and-analysis)

---

## Evaluation Environment Setup

### Start the Evaluation Simulator

The evaluation environment includes Gazebo, the AIC task board, robot controller, and scoring system.

```bash
# Terminal 1: Launch evaluation environment
export DBX_CONTAINER_MANAGER=docker
distrobox enter -r aic_eval -- /entrypoint.sh \
  ground_truth:=false \
  start_aic_engine:=true
```

**What this does:**
- Starts Gazebo physics simulation with UR5e robot + end-effector
- Spawns AIC task board with NIC mounts and SFP ports
- Launches `aic_controller` (impedance control loop)
- Launches `aic_adapter` (sensor fusion)
- Launches `aic_engine` (trial orchestrator & scoring)
- Sets `ground_truth:=false` → no cheating with TF ground truth

**Expected output:**
```
[aic_engine] Initializing trial orchestration...
[aic_bringup] Spawning task board at (0.15, -0.2, 0.0)
[aic_adapter] Sensor fusion active: camera @ 20 Hz, FTS @ 100 Hz
[gazebo] Simulation running at real-time
```

### Verify Environment is Ready

In a separate terminal:

```bash
# Check that all nodes are running
ros2 node list | grep -E "aic_engine|aic_adapter|aic_controller"

# Check topic throughput
ros2 topic hz /observation      # Should be ~20 Hz
ros2 topic hz /insert_cable     # Action topic (on-demand)

# Check TF tree (ground truth should NOT be present with ground_truth:=false)
ros2 run tf2_ros tf2_echo base gripper/tcp  # Should succeed
ros2 run tf2_ros tf2_echo base plug_base_link  # Should FAIL (no ground truth)
```

---

## Running Your Custom ACT Policy

### Set Checkpoint Path

```bash
# Point to your best trained checkpoint
export ACT_CHECKPOINT_PATH=~/devel/ws_aic_dexter/src/dexter/outputs/train/act_combined_v1/checkpoints/100000
```

### Launch the Policy

```bash
# Terminal 2: Run RunACTCustom policy
cd ~/devel/ws_aic_dexter/src/dexter

pixi run ros2 run aic_model aic_model \
  --ros-args \
  -p use_sim_time:=true \
  -p policy:=aic_example_policies.ros.RunACTCustom
```

**Expected output:**
```
[aic_model] Loading policy: aic_example_policies.ros.RunACTCustom
[RunACTCustom] Loading ACT policy from: /path/to/checkpoint/
[RunACTCustom] ACT Policy loaded on cuda
[RunACTCustom] Normalization statistics loaded successfully.
[aic_engine] Model transitioned to: CONFIGURED
[aic_engine] Model transitioned to: ACTIVATED
[aic_engine] Starting trial 1/3...
[RunACTCustom] RunACTCustom.insert_cable() start. Task: NIC_mount_0
```

### Monitor Policy Execution

```bash
# Terminal 3: Watch action/observation flow
ros2 topic echo /observation | head -20  # Sensor data
ros2 topic echo /motion_update --rate 5  # Robot commands

# Or view in RViz
rviz2 &
# Add Image display → /left_camera
# Add TF tree → visualize gripper vs board poses
```

---

## Testing Different Checkpoints

### Systematic Checkpoint Evaluation

Test checkpoints at different training steps to find the best one:

```bash
#!/bin/bash
# ~/devel/ws_aic_dexter/src/dexter/scripts/eval_checkpoints.sh

CHECKPOINT_DIR="~/devel/ws_aic_dexter/src/dexter/outputs/train/act_combined_v1/checkpoints"

for step in 10000 25000 50000 75000 100000 125000 150000 175000 200000; do
    if [ ! -d "$CHECKPOINT_DIR/$step" ]; then
        echo "Checkpoint $step not found, skipping..."
        continue
    fi

    echo ""
    echo "=============================================="
    echo "Evaluating checkpoint: step=$step"
    echo "=============================================="

    export ACT_CHECKPOINT_PATH="$CHECKPOINT_DIR/$step"

    # Run evaluation (manual: execute insert_cable action via ROS)
    # Option 1: Use aic_engine's config to run automated trials
    distrobox enter -r aic_eval -- /entrypoint.sh \
      ground_truth:=false \
      start_aic_engine:=true

    # In another terminal:
    pixi run ros2 run aic_model aic_model \
      --ros-args \
      -p use_sim_time:=true \
      -p policy:=aic_example_policies.ros.RunACTCustom

    # Wait for trials to complete (manually monitor aic_engine output)
    # Record scores from /insert_cable action result

    echo "✓ Checkpoint $step evaluation complete"
    sleep 5
done
```

### Single Checkpoint Evaluation

For detailed debugging of one checkpoint:

```bash
export ACT_CHECKPOINT_PATH=~/devel/ws_aic_dexter/src/dexter/outputs/train/act_combined_v1/checkpoints/100000

# Terminal 2
pixi run ros2 run aic_model aic_model \
  --ros-args \
  -p use_sim_time:=true \
  -p policy:=aic_example_policies.ros.RunACTCustom

# Terminal 3: Monitor detailed metrics
watch -n 1 'ros2 topic echo /insert_cable_result --rate 1'
ros2 service call /execute_trial "trial_id: 1" 2>/dev/null
```

---

## Comparing Policy Performance

### Baseline: CheatCode (Ground Truth)

CheatCode uses ground truth TF frames (only for reference, not allowed in evaluation):

```bash
# Terminal 1: Launch WITH ground truth
distrobox enter -r aic_eval -- /entrypoint.sh \
  ground_truth:=true \
  start_aic_engine:=true

# Terminal 2: Run CheatCode
pixi run ros2 run aic_model aic_model \
  --ros-args \
  -p use_sim_time:=true \
  -p policy:=aic_example_policies.ros.CheatCode

# Expected: Near-perfect insertion (100 pts × 3 trials)
# Use this as upper bound on realistic performance
```

### Policy Comparison Matrix

Run three policies and record results:

| Policy | Checkpoint | Trial 1 | Trial 2 | Trial 3 | Avg Score | Notes |
|--------|-----------|---------|---------|---------|-----------|-------|
| CheatCode | — | 100 | 100 | 100 | 100 | Ground truth baseline |
| ACT | 50k | 0 | 0 | 0 | 0 | Underfitting |
| ACT | 100k | 72 | 68 | 75 | 71.67 | ← Good |
| ACT | 150k | 71 | 70 | 74 | 71.67 | Plateau |
| SmolVLA | 100k | 65 | 62 | 68 | 65 | Multi-task overhead |

**Interpretation:**
- ACT at 100k steps: reasonable convergence
- ACT at 150k steps: no improvement (plateau phase)
- SmolVLA: slightly lower due to multi-task constraints

---

## Scoring Breakdown

The AIC evaluation uses a **3-tier scoring system**:

### Tier 1: Policy Validity (Pass/Fail)

**Criteria:**
- Policy is a valid ROS 2 Lifecycle node (unconfigured → configured → activated)
- Policy loads successfully without crashes
- Policy responds to `/insert_cable` action goal within timeout (30s)

**Failure causes:**
- Syntax errors in policy code
- Missing dependencies
- Action timeout (policy hangs)

**Points:** 0 (fail) or baseline (pass)

### Tier 2: Motion Quality (0-50 pts)

Evaluated over the 5-second CORRECT + DESCEND phases:

| Metric | Max Pts | Calculation | Penalty |
|--------|---------|-------------|----------|
| **Smoothness (Jerk)** | 15 pts | `max_jerk < 50 m/s³` | -3 pts/violation |
| **Force Limits** | 15 pts | `force_z < 20 N sustained >1s` | -5 pts if violated |
| **Collision Avoidance** | 10 pts | No self-collisions, no board hits | -10 pts on any |
| **Time Efficiency** | 10 pts | Insertion time < 8s (DESCEND phase) | -1 pt per extra second |

**Example:**
```
Motion Quality Score:
  Smoothness: 15/15 (clean jerk profile)
  Force:      10/15 (-5 for force spike at 25N)
  Collision:  10/10 (no hits)
  Efficiency: 8/10  (-2 for slow descent)
  ────────────────
  Total:      43/50
```

### Tier 3: Insertion Success (0-75 pts per trial × 3 trials = 0-225 pts)

Only awarded if Tier 1 passes and Tier 2 score > 0:

| Metric | Max Pts | Success Criteria |
|--------|---------|---|
| **Insertion Depth** | 25 pts | Full insertion (>95mm into port) |
| **Lateral Alignment** | 25 pts | <2mm lateral error at final pose |
| **Rotational Alignment** | 15 pts | <10° rotation error at final pose |
| **Repeatability** | 10 pts | All 3 trials within 5% of each other |

**Bonus:** +25 pts if all 3 trials succeed with >90 pts each (consistency bonus)

**Example 3-trial result:**
```
Trial 1: 72 pts (85mm insertion, 1.5mm lateral error)
Trial 2: 75 pts (92mm insertion, 1.2mm lateral error)
Trial 3: 70 pts (82mm insertion, 2.5mm lateral error)

Tier 3 Total: 72 + 75 + 70 = 217 pts
Bonus: +25 pts (all trials >70) → 242 pts

Final Score: 100 (Tier 1) + 43 (Tier 2) + 242 (Tier 3) = 385 pts
```

---

## Debugging Failed Evaluations

### Symptom: Policy Doesn't Load

```
[ERROR] Failed to load policy: aic_example_policies.ros.RunACTCustom
ModuleNotFoundError: No module named 'aic_example_policies.ros'
```

**Fix:**
```bash
# Reinstall the policy package after modifying RunACTCustom.py
cd ~/devel/ws_aic_dexter/src/dexter
pixi run pip install -e aic_example_policies/

# Or use colcon
colcon build --packages-select aic_example_policies
source install/setup.bash
```

### Symptom: Robot Doesn't Move

```
[INFO] RunACTCustom.insert_cable() start...
[INFO] Action: [0.001 0.002 -0.003 ...]
[WARN] Robot not moving!
```

**Diagnosis:**
```bash
# Check 1: Is use_sim_time set?
ros2 param get /aic_model use_sim_time
# Should print: Boolean value is: true

# Check 2: Is the motion_update topic being published?
ros2 topic echo /motion_update --rate 10

# Check 3: Is the controller responding?
ros2 topic echo /controller_state --rate 10
```

**Common cause:** `use_sim_time:=false` (Gazebo time vs wall time mismatch)

**Fix:**
```bash
pixi run ros2 run aic_model aic_model \
  --ros-args \
  -p use_sim_time:=true  # ← CRITICAL for simulation
  -p policy:=aic_example_policies.ros.RunACTCustom
```

### Symptom: Robot Jumps to Wrong Position

```
[WARN] Large step detected: [0.5, 0.3, 0.2, ...]
[ERROR] Robot moved 500mm in one step!
```

**Diagnosis:** You're probably sending delta actions as absolute poses:

```python
# WRONG:
motion_update.target_pose = delta_pose  # [0.001, 0.002, ...]
motion_update.header.frame_id = "base_link"  # ← Wrong frame!

# Gripper at [0.3, 0.2, 0.8] in base_link
# Controller interprets delta [0.001, 0.002, ...] as absolute target
# → Jumps to [0.001, 0.002, ...] (wildly wrong!)
```

**Fix:** Verify in RunACTCustom.py around line 340:
```python
motion_update.header.frame_id = "gripper/tcp"  # ← Must be TCP frame!
```

### Symptom: Poor Insertion Accuracy

```
Trial 1: 40 pts (lateral error 5mm)
Trial 2: 35 pts (lateral error 6mm)
Trial 3: 38 pts (lateral error 5.5mm)
```

**Diagnosis:** Likely one of:

1. **Normalisation stats mismatch:**
   ```bash
   # Verify checkpoint is from YOUR dataset
   ls -la $ACT_CHECKPOINT_PATH/policy_preprocessor*
   # Should show files, not "No such file or directory"
   ```

2. **Image preprocessing mismatch:**
   ```python
   # Check in RunACTCustom.py:
   # Resolution: must be 256×288 (height × width)
   # Normalization: must use checkpoint's stats
   ```

3. **Force feedback not working:**
   ```bash
   # Monitor force in real-time
   ros2 topic echo /observation | grep -A3 "wrench"
   # Should show non-zero values during DESCEND phase
   ```

4. **Model is undertrained:**
   ```bash
   # Try a later checkpoint (more training steps)
   export ACT_CHECKPOINT_PATH=.../checkpoints/200000  # ← Not 50000
   ```

**Debug script:**
```bash
#!/bin/bash
# Print model diagnostics

CKPT_PATH="$ACT_CHECKPOINT_PATH"

echo "Checkpoint: $CKPT_PATH"
echo "Model config:"
cat "$CKPT_PATH/config.json" | jq '.observation_dim, .action_dim, .chunk_size'

echo ""
echo "Normaliser stats:"
ls -la "$CKPT_PATH"/policy_preprocessor*

echo ""
echo "Observation state dim in stats:"
# (Would need to decode safetensors, so print advisory instead)
echo "  ✓ Verify state.mean and state.std are (1, 32) shape"
```

### Symptom: Force Limit Exceeded

```
[WARN] Force limit exceeded: 45.3 N — halting!
```

**Expected during insertion**, but >40 N causes policy to halt (AIC penalty).

**Diagnosis:**
```python
# In RunACTCustom.py, force monitoring:
if abs(force_z) > 40.0:
    send_feedback("force_limit_exceeded")
    return False  # ← Early exit
```

**Why it happens:**
- Insertion geometry misalignment (gripper not perfectly aligned)
- Too aggressive DESCEND phase (dz too large)
- FTS sensor drifting (should be tared before each trial)

**Fix:**
- **Retrain with gentler DESCEND actions** (smaller dz chunk)
- **Improve CORRECT phase alignment** (spend more time centering before descending)
- Verify FTS taring before trials

---

## Recording and Analysis

### Record ROS Bag for Offline Analysis

```bash
# Terminal 4: Record all topics during policy execution
mkdir -p ~/aic_eval_bags
ros2 bag record -a -o ~/aic_eval_bags/trial_01 --duration 120

# This captures:
#   /observation → sensor data
#   /motion_update → robot commands
#   /controller_state → actual robot state
#   /insert_cable_result → final score
```

### Playback and Analyze

```bash
# Play back at 1x speed (respects sim_time)
ros2 bag play ~/aic_eval_bags/trial_01

# In another terminal, analyze
ros2 topic echo /insert_cable_result  # Final score
```

### Post-Trial Metrics

After each trial, check:

```bash
# AIC Engine logs the result
tail -50 ~/.local/share/aic_engine/latest_trial.json

# Example output:
{
  "trial_id": 1,
  "task": "NIC_mount_0",
  "outcome": "success",
  "tier_1_score": 100,
  "tier_2_score": 43,
  "tier_3_score": 75,
  "total_score": 218,
  "insertion_depth_mm": 92.5,
  "lateral_error_mm": 1.3,
  "rotation_error_deg": 3.2,
  "duration_sec": 7.5,
  "max_force_n": 38.2,
  "jerk_violations": 0
}
```

### Visualize Insertion Trajectory

```python
#!/usr/bin/env python3
# ~/devel/ws_aic_dexter/src/dexter/scripts/plot_insertion.py

import numpy as np
import matplotlib.pyplot as plt
from rosbag2_py import SequentialReader

# Load rosbag
reader = SequentialReader('~/aic_eval_bags/trial_01')

# Extract TCP trajectory
tcp_x, tcp_y, tcp_z = [], [], []
forces_z = []
times = []

while reader.has_next():
    topic, data, ts = reader.read_next()
    if topic == '/observation':
        obs = data
        tcp_x.append(obs.controller_state.tcp_pose.position.x)
        tcp_y.append(obs.controller_state.tcp_pose.position.y)
        tcp_z.append(obs.controller_state.tcp_pose.position.z)
        forces_z.append(obs.wrist_wrench.wrench.force.z)
        times.append(ts / 1e9)

# Plot
fig, axes = plt.subplots(2, 2, figsize=(12, 10))

# Trajectory in XYZ
axes[0, 0].plot(tcp_x, tcp_y, 'b-o')
axes[0, 0].set_xlabel('X (m)')
axes[0, 0].set_ylabel('Y (m)')
axes[0, 0].set_title('Gripper XY Trajectory')
axes[0, 0].grid(True)

# Z-axis descent
axes[0, 1].plot(times, tcp_z, 'r-')
axes[0, 1].set_xlabel('Time (s)')
axes[0, 1].set_ylabel('Z (m)')
axes[0, 1].set_title('Gripper Z (Insertion Depth)')
axes[0, 1].grid(True)

# Force profile
axes[1, 0].plot(times, forces_z, 'g-')
axes[1, 0].axhline(y=40, color='r', linestyle='--', label='40N penalty limit')
axes[1, 0].set_xlabel('Time (s)')
axes[1, 0].set_ylabel('Force Z (N)')
axes[1, 0].set_title('Z-Force During Insertion')
axes[1, 0].legend()
axes[1, 0].grid(True)

# Speed (dz/dt)
dz_dt = np.diff(tcp_z) / np.diff(times)
axes[1, 1].plot(times[1:], dz_dt * 1000, 'c-')  # Convert to mm/s
axes[1, 1].set_xlabel('Time (s)')
axes[1, 1].set_ylabel('Insertion Speed (mm/s)')
axes[1, 1].set_title('Descent Speed Over Time')
axes[1, 1].grid(True)

plt.tight_layout()
plt.savefig('~/aic_eval_bags/insertion_analysis.png')
plt.show()
```

---

## Summary: Evaluation Workflow

```
1. Start evaluation environment
   distrobox enter -r aic_eval -- /entrypoint.sh ...

2. Launch policy
   pixi run ros2 run aic_model aic_model \
     -p policy:=aic_example_policies.ros.RunACTCustom

3. Monitor via TensorBoard/RViz (optional)
   rviz2 &

4. Wait for trials to complete (aic_engine handles this)
   Expected: 3 trials × ~8 seconds = ~30 seconds total

5. Check results
   tail ~/.local/share/aic_engine/latest_trial.json

6. Compare checkpoints
   Repeat steps 2-5 with different ACT_CHECKPOINT_PATH values

7. Select best checkpoint
   Deploy to official evaluation container

8. (Optional) Analyze insertion trajectory
   python3 scripts/plot_insertion.py
```

**Timeline:** ~1 hour to evaluate 5 checkpoints (3 trials each)
