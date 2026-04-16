#
#  Copyright (C) 2026 Intrinsic Innovation LLC
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
#
"""
RunACTCustom: Custom ACT policy for locally-trained models with 32-dim observations and 7-dim delta-pose actions.

Key differences from RunACT.py (HuggingFace reference implementation):
1. Observation space: 32-dim (includes force/torque) instead of 26-dim
2. Action space: 7-dim delta pose in TCP frame (not 13-dim absolute in base_link)
3. Model loading: Local checkpoint instead of HuggingFace snapshot
4. Force safety: Monitor Z-force and halt if >40N (AIC penalty threshold)

Dataset specification:
  - observation.state: 32-dim [tcp_pose(7), tcp_vel(6), tcp_err(6), joints(7), force(3), torque(3)]
  - action: 7-dim [delta_pos(3), delta_quat(4)] in TCP frame
  - 3 cameras: left, center, right at 256x288 AV1 codec, 20 fps

Training configuration:
  - chunk_size=100 (5 seconds at 20 Hz)
  - batch_size=16
  - steps=100000 (individual batches) or 200000 (combined)
"""

import os

os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"

import time
import json
import torch
import numpy as np
import cv2
import draccus
from pathlib import Path
from typing import Callable, Dict, Any, List
from rclpy.node import Node
from geometry_msgs.msg import Pose, Vector3, Quaternion

from aic_model.policy import (
    GetObservationCallback,
    MoveRobotCallback,
    Policy,
    SendFeedbackCallback,
)
from aic_model_interfaces.msg import Observation
from aic_task_interfaces.msg import Task

from aic_control_interfaces.msg import (
    MotionUpdate,
    TrajectoryGenerationMode,
)
from geometry_msgs.msg import Wrench

# LeRobot & Safetensors
from lerobot.policies.act.modeling_act import ACTPolicy
from lerobot.policies.act.configuration_act import ACTConfig
from safetensors.torch import load_file

# Observation slice indices from zss_collection
# These define where each component starts in the 32-dim state vector
TCP_POSE_SLICE = slice(0, 7)  # xyz + qxyzw
TCP_VEL_SLICE = slice(7, 13)  # linear + angular velocity
TCP_ERR_SLICE = slice(13, 19)  # position + orientation error
JOINT_SLICE = slice(19, 26)  # joint positions (j0-j5, j6=0 always)
FORCE_SLICE = slice(26, 29)  # compensated force xyz
TORQUE_SLICE = slice(29, 32)  # compensated torque xyz


class RunACTCustom(Policy):
    """Custom ACT policy for locally-trained models with proper observation/action handling."""

    def __init__(self, parent_node: Node):
        super().__init__(parent_node)
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

        self.get_logger().info(
            "RunACTCustom: Custom ACT policy for 32-dim obs + 7-dim delta actions"
        )

        # -------------------------------------------------------------------------
        # 1. Configuration & Weights Loading
        # -------------------------------------------------------------------------

        # Load checkpoint path from environment or use default
        checkpoint_path = Path(
            os.environ.get(
                "ACT_CHECKPOINT_PATH",
                "/devel/ws_aic_dexter/src/dexter/outputs/train/act_combined_v1/checkpoints/100000",
            )
        ).expanduser()

        if not checkpoint_path.exists():
            self.get_logger().warn(
                f"Checkpoint path not found: {checkpoint_path}\n"
                f"Set ACT_CHECKPOINT_PATH environment variable to the correct path."
            )

        policy_path = checkpoint_path

        self.get_logger().info(f"Loading ACT policy from: {policy_path}")

        # Load Config Manually (Fixes 'Draccus' error by removing unknown 'type' field)
        config_file = policy_path / "config.json"
        with open(config_file, "r") as f:
            config_dict = json.load(f)
            if "type" in config_dict:
                del config_dict["type"]

        config = draccus.decode(ACTConfig, config_dict)

        # Verify observation and action dimensions
        if config.observation_dim != 32:
            self.get_logger().warn(
                f"Config observation_dim={config.observation_dim}, expected 32. "
                "Your model may be trained on different data."
            )
        if config.action_dim != 7:
            self.get_logger().warn(
                f"Config action_dim={config.action_dim}, expected 7. "
                "Your model may be trained on different data."
            )

        # Load Policy Architecture & Weights
        self.policy = ACTPolicy(config)
        model_weights_path = policy_path / "model.safetensors"
        self.policy.load_state_dict(load_file(model_weights_path))
        self.policy.eval()
        self.policy.to(self.device)

        self.get_logger().info(f"ACT Policy loaded on {self.device}")

        # -------------------------------------------------------------------------
        # 2. Normalization Stats Loading
        # -------------------------------------------------------------------------
        stats_files = list(policy_path.glob("policy_preprocessor_*_normalizer.safetensors"))
        if not stats_files:
            raise FileNotFoundError(
                f"No normalizer file found in {policy_path}. "
                "Expected policy_preprocessor_*_normalizer.safetensors"
            )

        stats_path = stats_files[0]
        stats = load_file(stats_path)

        # Helper to extract and shape stats for broadcasting
        def get_stat(key, shape):
            if key not in stats:
                self.get_logger().warn(f"Stat key not found: {key}")
                return None
            return stats[key].to(self.device).view(*shape)

        # Image Stats (1, 3, 1, 1) for broadcasting against (Batch, Channel, Height, Width)
        self.img_stats = {
            "left": {
                "mean": get_stat("observation.images.left_camera.mean", (1, 3, 1, 1)),
                "std": get_stat("observation.images.left_camera.std", (1, 3, 1, 1)),
            },
            "center": {
                "mean": get_stat("observation.images.center_camera.mean", (1, 3, 1, 1)),
                "std": get_stat("observation.images.center_camera.std", (1, 3, 1, 1)),
            },
            "right": {
                "mean": get_stat("observation.images.right_camera.mean", (1, 3, 1, 1)),
                "std": get_stat("observation.images.right_camera.std", (1, 3, 1, 1)),
            },
        }

        # Robot State Stats (1, 32) - NOW 32-dim instead of 26-dim!
        self.state_mean = get_stat("observation.state.mean", (1, -1))
        self.state_std = get_stat("observation.state.std", (1, -1))

        if self.state_mean is not None:
            state_dim = self.state_mean.shape[1]
            if state_dim != 32:
                self.get_logger().warn(
                    f"Loaded state stats have dim={state_dim}, expected 32. "
                    "Check that your training dataset has proper dimensions."
                )

        # Action Stats (1, 7) - Delta pose: [dx, dy, dz, dqx, dqy, dqz, dqw]
        self.action_mean = get_stat("action.mean", (1, -1))
        self.action_std = get_stat("action.std", (1, -1))

        # Config
        self.image_scaling = 0.25  # Must match training preprocessing

        self.get_logger().info("Normalization statistics loaded successfully.")
        self.get_logger().info(f"  observation.state dim: {self.state_mean.shape}")
        self.get_logger().info(f"  action dim: {self.action_mean.shape}")

    @staticmethod
    def _img_to_tensor(
        raw_img,
        device: torch.device,
        scale: float,
        mean: torch.Tensor,
        std: torch.Tensor,
    ) -> torch.Tensor:
        """Converts ROS Image -> Resized -> Permuted -> Normalized Tensor."""
        # 1. Bytes to Numpy (H, W, C)
        img_np = np.frombuffer(raw_img.data, dtype=np.uint8).reshape(
            raw_img.height, raw_img.width, 3
        )

        # 2. Resize
        if scale != 1.0:
            img_np = cv2.resize(
                img_np, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA
            )

        # 3. To Tensor -> Permute (HWC -> CHW) -> Float -> Div(255) -> Batch Dim
        tensor = (
            torch.from_numpy(img_np)
            .permute(2, 0, 1)
            .float()
            .div(255.0)
            .unsqueeze(0)
            .to(device)
        )

        # 4. Normalize (Apply Mean/Std)
        return (tensor - mean) / std

    def prepare_observations(self, obs_msg: Observation) -> Dict[str, torch.Tensor]:
        """
        Convert ROS Observation message into dictionary of normalized tensors.

        Constructs 32-dim state vector:
          [tcp_pose(7), tcp_vel(6), tcp_err(6), joints(7), force(3), torque(3)]
        """

        # --- Process Cameras ---
        obs = {
            "observation.images.left_camera": self._img_to_tensor(
                obs_msg.left_image,
                self.device,
                self.image_scaling,
                self.img_stats["left"]["mean"],
                self.img_stats["left"]["std"],
            ),
            "observation.images.center_camera": self._img_to_tensor(
                obs_msg.center_image,
                self.device,
                self.image_scaling,
                self.img_stats["center"]["mean"],
                self.img_stats["center"]["std"],
            ),
            "observation.images.right_camera": self._img_to_tensor(
                obs_msg.right_image,
                self.device,
                self.image_scaling,
                self.img_stats["right"]["mean"],
                self.img_stats["right"]["std"],
            ),
        }

        # --- Process Robot State (32-dim) ---
        tcp_pose = obs_msg.controller_state.tcp_pose
        tcp_vel = obs_msg.controller_state.tcp_velocity
        wrench = obs_msg.wrist_wrench.wrench

        state_np = np.array(
            [
                # TCP Position (3)
                tcp_pose.position.x,
                tcp_pose.position.y,
                tcp_pose.position.z,
                # TCP Orientation (4) - quaternion
                tcp_pose.orientation.x,
                tcp_pose.orientation.y,
                tcp_pose.orientation.z,
                tcp_pose.orientation.w,
                # TCP Linear Vel (3)
                tcp_vel.linear.x,
                tcp_vel.linear.y,
                tcp_vel.linear.z,
                # TCP Angular Vel (3)
                tcp_vel.angular.x,
                tcp_vel.angular.y,
                tcp_vel.angular.z,
                # TCP Error (6) - position + orientation
                *obs_msg.controller_state.tcp_error,
                # Joint Positions (7)
                *obs_msg.joint_states.position[:7],
                # Compensated Force (3) - wrist wrench FTS
                wrench.force.x,
                wrench.force.y,
                wrench.force.z,
                # Compensated Torque (3) - wrist wrench FTS
                wrench.torque.x,
                wrench.torque.y,
                wrench.torque.z,
            ],
            dtype=np.float32,
        )

        # Sanity check
        if state_np.shape[0] != 32:
            self.get_logger().warn(
                f"State vector dim={state_np.shape[0]}, expected 32. Check observation construction."
            )

        # Normalize State
        raw_state_tensor = (
            torch.from_numpy(state_np).float().unsqueeze(0).to(self.device)
        )
        obs["observation.state"] = (raw_state_tensor - self.state_mean) / self.state_std

        return obs, state_np  # Return both normalized and raw for debugging

    def insert_cable(
        self,
        task: Task,
        get_observation: GetObservationCallback,
        move_robot: MoveRobotCallback,
        send_feedback: SendFeedbackCallback,
        **kwargs,
    ):
        """Execute ACT policy for cable insertion task."""
        self.policy.reset()
        self.get_logger().info(f"RunACTCustom.insert_cable() start. Task: {task}")

        start_time = time.time()

        # Use task time limit if available, else 180s default
        time_limit = getattr(task, "time_limit", 180.0)
        self.get_logger().info(f"Time limit: {time_limit}s")

        action_count = 0

        # Main inference loop
        while time.time() - start_time < time_limit:
            loop_start = time.time()

            # 1. Get & Process Observation
            observation_msg = get_observation()

            if observation_msg is None:
                self.get_logger().warn("No observation received.")
                continue

            obs_tensors, state_raw = self.prepare_observations(observation_msg)

            # 2. Force Safety Check
            # FORCE_SLICE = [26:29] is compensated_force xyz
            force_z = state_raw[FORCE_SLICE][2]  # Z-force
            if abs(force_z) > 40.0:
                self.get_logger().warn(
                    f"Force limit exceeded: {force_z:.1f} N (threshold: 40 N) — halting!"
                )
                send_feedback("force_limit_exceeded")
                return False

            # 3. Model Inference
            with torch.inference_mode():
                # Returns shape [1, 7] - delta pose chunk at current step
                normalized_action = self.policy.select_action(obs_tensors)

            # 4. Un-normalize Action
            # Formula: (norm * std) + mean
            raw_action_tensor = (normalized_action * self.action_std) + self.action_mean

            # 5. Extract Action & Command
            # raw_action_tensor is [1, 7] -> extract [0] to get 7-dim vector
            action = raw_action_tensor[0].cpu().numpy()

            # action = [dx, dy, dz, dqx, dqy, dqz, dqw] (delta pose in TCP frame)
            delta_pos = action[:3]
            delta_quat = action[3:7]

            self.get_logger().debug(
                f"Step {action_count}: delta_pos={delta_pos}, delta_quat={delta_quat}"
            )

            # 6. Create MotionUpdate Command
            # CRITICAL: Send delta as MODE_POSITION in gripper/tcp frame, NOT base_link!
            motion_update = MotionUpdate()
            motion_update.trajectory_generation_mode.mode = (
                TrajectoryGenerationMode.MODE_POSITION
            )

            # Delta pose in TCP frame
            motion_update.target_pose = Pose(
                position=Vector3(
                    x=float(delta_pos[0]),
                    y=float(delta_pos[1]),
                    z=float(delta_pos[2]),
                ),
                orientation=Quaternion(
                    x=float(delta_quat[0]),
                    y=float(delta_quat[1]),
                    z=float(delta_quat[2]),
                    w=float(delta_quat[3]),
                ),
            )

            # Set reference frame to gripper/tcp (TCP frame, not base_link!)
            motion_update.header.frame_id = "gripper/tcp"
            motion_update.header.stamp = self.get_clock().now().to_msg()

            # Set impedance parameters
            motion_update.target_stiffness = np.diag([100.0, 100.0, 100.0, 50.0, 50.0, 50.0]).flatten()
            motion_update.target_damping = np.diag([40.0, 40.0, 40.0, 15.0, 15.0, 15.0]).flatten()

            motion_update.wrench_feedback_gains_at_tip = [0.5, 0.5, 0.5, 0.0, 0.0, 0.0]

            # Send command
            move_robot(motion_update=motion_update)
            send_feedback(f"action {action_count}")

            action_count += 1

            # Maintain control rate
            elapsed = time.time() - loop_start
            time.sleep(max(0, 0.25 - elapsed))

        self.get_logger().info(
            f"RunACTCustom.insert_cable() finished. "
            f"Actions executed: {action_count}, elapsed: {time.time() - start_time:.1f}s"
        )
        return True
