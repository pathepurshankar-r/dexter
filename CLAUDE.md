# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is the **AI for Industry Challenge (AIC) Toolkit** — an open competition toolkit for developing robotic solutions to cable insertion tasks. The codebase is structured as a ROS 2 workspace with both participant-facing and organizer-facing components. The primary development workflow uses Pixi for Python package management and Colcon for ROS 2 build orchestration.

**Key Distribution:** The official evaluation uses **ROS 2 Kilted Kaiju**. If developing with a different ROS 2 distribution (Humble, Jazzy), you are responsible for ensuring compatibility.

---

## Build, Test, and Lint Commands

### Building the Workspace

**Using Colcon (C++/ROS 2 packages):**
```bash
colcon build --cmake-args -DCMAKE_BUILD_TYPE=Release
```

**Single package build:**
```bash
colcon build --packages-select <package_name>
```

### Running Tests

**All tests:**
```bash
colcon test
```

**Single package tests:**
```bash
colcon test --packages-select <package_name>
```

### Code Style and Type Checking

**Python: Black formatting check** (enforced by CI):
```bash
black --check .
```

**Python: isort import sorting check** (aic_utils/lerobot_robot_aic):
```bash
isort -c aic_utils/lerobot_robot_aic
```

**Python: Pyright type checking** (aic_utils/lerobot_robot_aic):
```bash
pyright
```

**C++: clang-format check:**
```bash
clang-format -i <file>  # or DoozyX/clang-format-lint-action v0.20 for CI
```

### Development Workflow with Pixi

**Install dependencies and activate environment:**
```bash
pixi run python -m pip install -e .  # for local packages
pixi shell
source pixi_env_setup.sh  # sets RMW_IMPLEMENTATION and ZENOH_CONFIG
```

---

## Architecture Overview

### Two-Component System

The toolkit divides into **organizer-provided evaluation components** and **participant-implemented model components**, connected via ROS 2:

#### Evaluation Component (Organizer-Provided)
- **`aic_engine`**: Trial orchestrator. Manages lifecycle, spawns task boards, validates scoring.
- **`aic_bringup`**: Launch files. Starts Gazebo simulation, robot, controllers, sensors.
- **`aic_controller`**: Force-controlled robot manipulator (UR5e). Handles cartesian impedance, joint control, force/torque limits.
- **`aic_adapter`**: Sensor fusion, data synchronization between robot and simulation.

#### Participant Component (What You Submit)
- **`aic_model`**: ROS 2 Lifecycle node framework. Provides policy integration boilerplate; you implement a Python policy class that gets dynamically loaded at runtime.
- **Your custom policy**: Processes sensor data (camera images, joint states, force/torque, TF frames) and commands robot motion via standard ROS topics/services.

### Key Packages

| Package | Purpose | Language | Type |
|---------|---------|----------|------|
| **aic_model** | Lifecycle node + policy loader | Python | Entry point for participants |
| **aic_example_policies** | Reference implementations (WaveArm, CheatCode, RunACT) | Python | Examples, not for submission |
| **aic_interfaces** | ROS 2 msgs, srvs, actions (InsertCable action, Observation, MotionUpdate, etc.) | MSG/SRV/ACT | Communication contracts |
| **aic_engine** | Trial execution state machine, task board spawning, validation | C++ | Evaluation orchestrator |
| **aic_bringup** | Launch files (aic_gz_bringup.launch.py) for simulation and robot | YAML/Python | Environment setup |
| **aic_controller** | Robot control (impedance, joint modes, force limits) | C++ | Motion command executor |
| **aic_adapter** | Sensor fusion, TF synchronization | C++ | Real sensor bridging |
| **aic_description** | Robot/environment URDF/SDF/XACRO files | URDF/XACRO | Model descriptions |
| **aic_gazebo** | Gazebo plugins, custom components | C++ | Simulation extensions |
| **aic_scoring** | Trial success/failure criteria and metrics | Python/C++ | Evaluation metrics |
| **aic_assets** | 3D model files (STL, DAE, etc.) | Mesh assets | Visual/collision geometry |
| **aic_utils** | Utility packages: lerobot_robot_aic, aic_training_interfaces, aic_teleoperation | Python/C++ | Support libraries |

### Communication Flow

```
Participant Policy (aic_model)
    ↓ subscribes to
Observation (Sensor data: camera, joint state, force/torque, TF frames)
    ↓
Publishes to
MotionUpdate (Cartesian or joint targets)
    ↓
aic_controller (Impedance control)
    ↓
Gazebo + UR5e Robot
    ↓
aic_engine (Monitors task board state, validates completion)
```

---

## High-Level Data Flow

1. **Launch Environment** (`aic_bringup`): Gazebo, robot, controller, sensors start. `aic_engine` optionally auto-orchestrates trials.
2. **Engine Initialization** (`aic_engine`):
   - Validates participant model is a lifecycle node (initial state: unconfigured).
   - Spawns task board with NIC mounts, SC ports, connectors (randomizable positions).
   - Optionally publishes ground truth TF frames for debugging.
3. **Policy Loop**:
   - Model receives `InsertCable` action goal from engine.
   - Policy subscribes to `Observation` (sensor fusion: images, joint states, force/torque, TF).
   - Policy computes and publishes `MotionUpdate` commands.
   - Controller executes commands, respecting force/torque limits and impedance.
4. **Scoring**: Engine monitors task completion (cable inserted successfully, duration, forces).

---

## Key Architectural Decisions

### ROS 2 Lifecycle Nodes
- Participant models **must** be ROS 2 Lifecycle nodes (unconfigured → configured → activated states).
- Engine validates state transitions; models that reject goals while configured are rejected.
- This ensures deterministic behavior and clean teardown.

### Policy as Dynamic Class
- `aic_model` node dynamically loads your policy class at runtime.
- Implement `Policy` base class in `aic_model/policy.py`; define your subclass as a Python module.
- Avoids recompilation; enables easy experimentation.

### Sensor Fusion (Adapter)
- Raw simulation/hardware data (camera images, joint states, forces) flows through `aic_adapter` which synchronizes timestamps and publishes a unified `Observation` message.
- Participant policy consumes this single message, not raw topics.

### Deterministic Task Board Spawning
- Engine reads YAML config; spawns task board entities dynamically in Gazebo.
- Supports 5 NIC rails, 2 SC rails, 6 mount rails with randomizable poses (translation + rotation per component).
- Ground truth TF frames optional; disabled in official evaluation.

---

## Development Workflow

### 1. Set Up Environment
```bash
# Activate Pixi environment (handles ROS 2, lerobot, etc.)
pixi shell
source pixi_env_setup.sh

# Build workspace
colcon build --cmake-args -DCMAKE_BUILD_TYPE=Release
source install/setup.bash
```

### 2. Run Simulation + Your Policy

**Launch simulation with ground truth (for debugging):**
```bash
ros2 launch aic_bringup aic_gz_bringup.launch.py \
  ground_truth:=true \
  spawn_task_board:=true
```

**In another terminal, run your policy:**
```bash
pixi run ros2 run aic_model aic_model --ros-args \
  -p use_sim_time:=true \
  -p policy:=my_package.my_policy_class
```

**Or run engine-orchestrated trials (qualification mode):**
```bash
ros2 launch aic_bringup aic_gz_bringup.launch.py \
  ground_truth:=false \
  start_aic_engine:=true
```

### 3. Test and Iterate
- Record rosbags for debugging: `ros2 bag record -a`.
- Inspect task board state: Use TF frames, camera feeds in Gazebo or RViz.
- Verify force/torque compliance: Check controller state.

### 4. Style and Type Checking
```bash
black --check .
isort -c aic_utils/lerobot_robot_aic
pyright
```

### 5. Submit
- Package your policy in a container using `docker/aic_model/Dockerfile`.
- Test locally: `docker run -it <image> /entrypoint.sh ...`.
- Upload to official registry (see `docs/submission.md`).

---

## Important Files and Conventions

### Configuration Files
- **`pixi.toml`**: Workspace-level dependencies (ROS 2, lerobot, mujoco, numpy, pyright, black, isort).
- **`aic_model/pixi.toml`**: Package-specific Pixi config.
- **`pyrightconfig.json`**: Type checking config (includes `aic_utils/lerobot_robot_aic`).
- **`.isort.cfg`**: Import sorting config (black-compatible profile).
- **`.clang-format`**: C++ style guide.
- **`pixi_env_setup.sh`**: Sets `RMW_IMPLEMENTATION=rmw_zenoh_cpp`, `ZENOH_CONFIG_OVERRIDE`.

### Launch Parameters (aic_bringup, aic_engine)
**Engine:**
- `config_file_path`: YAML trial config.
- `model_node_name`: Participant lifecycle node name (default: `aic_model`).
- `ground_truth`: Publish ground truth TF frames (disable in eval).
- Timeouts: `model_discovery_timeout_seconds`, `model_configure_timeout_seconds`, etc.

**Bringup:**
- `ground_truth`: Enable/disable ground truth TF.
- `spawn_task_board`: Spawn task board at launch.
- `start_aic_engine`: Launch `aic_engine` automatically.
- Robot pose: `robot_x`, `robot_y`, `robot_z`, `robot_roll`, `robot_pitch`, `robot_yaw`.
- Task board pose: `task_board_x`, `task_board_y`, `task_board_z`, etc.

### ROS 2 Actions and Messages
- **Action**: `aic_task_interfaces/InsertCable` — Engine sends task goal; your policy responds with result.
- **Message**: `aic_model_interfaces/Observation` — Unified sensor observation (images, joint state, force/torque, TF).
- **Message**: `aic_control_interfaces/MotionUpdate` — Your policy publishes target positions/velocities.
- See `aic_interfaces/` subdirectories for all message/service/action definitions.

---

## Testing and CI

### Local Tests
```bash
colcon test --packages-select <package>
```

### CI Pipeline (GitHub Actions)
1. **`build.yml`**: Colcon build in ROS 2 Kilted container; skips tests (TODO: enable).
2. **`pixi.yml`**: Isort + Pyright on `aic_utils/lerobot_robot_aic`.
3. **`style.yml`**: Black on all Python; clang-format on all C++.

### Important: Tests are Skipped in CI
The `build.yml` workflow has `skip-tests: true`. If you add unit tests, they will not automatically run in CI until this is changed.

---

## Common Tasks

### Implement a New Policy
1. Create a Python class inheriting from `aic_model/aic_model/policy.py:Policy`.
2. Implement `insert_cable()` callback to handle `InsertCable` action goals.
3. Subscribe to `Observation`, publish `MotionUpdate`.
4. Register module path in `aic_model` node launch.
5. See `aic_example_policies/aic_example_policies/ros/WaveArm.py` for minimal example.

### Add a New Message, Service, or Action
1. Create `.msg`, `.srv`, or `.action` file in appropriate `aic_interfaces/*/msg|srv|action/`.
2. Run `colcon build` to generate Python/C++ bindings.
3. Import generated classes in your code.

### Debug with Ground Truth
- Set `ground_truth:=true` in `aic_bringup` launch.
- TF frames published: `plug_base_link`, `port_base_link`, etc.
- Use `tf2_echo` to inspect poses: `ros2 run tf2_ros tf2_echo base plug_base_link`.

### Record and Playback Trials
```bash
ros2 bag record -a -o trial_01  # Record all topics
ros2 bag play trial_01           # Playback (respects sim time)
```

---

## Troubleshooting Tips

- **ROS distro mismatch**: Ensure you're using ROS 2 Kilted for evaluation compatibility.
- **Zenoh middleware**: Set `RMW_IMPLEMENTATION=rmw_zenoh_cpp` (done by `pixi_env_setup.sh`).
- **Shared memory buffering**: If running containers or IPC issues arise, adjust `ZENOH_CONFIG_OVERRIDE`.
- **Type errors**: Run `pyright` on your policy code; ensure imports match actual package structure.
- **Task board not spawning**: Check `aic_engine` logs; verify config YAML syntax and entity names.

---

## References

- **Policy Integration**: `docs/policy.md`
- **Challenge Rules**: `docs/challenge_rules.md`
- **AIC Interfaces**: `docs/aic_interfaces.md`
- **Submission**: `docs/submission.md`
- **Troubleshooting**: `docs/troubleshooting.md`

#Notes
- Add Claude Hooks for running the automated tests
