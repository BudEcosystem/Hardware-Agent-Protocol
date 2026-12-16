"""Viewer-side Dear ImGui Studio plugin for TendoBrick v1.3.1 Universal Arm."""

from __future__ import annotations

import messages as user_messages
from mujoco.studio import messages
from mujoco.studio import plugin
from mujoco.studio.app import plugins as app_plugins

imgui = app_plugins.imgui

MODE_LABELS: tuple[str, ...] = (
    "idle_home  (Manual Joint Control)",
    "microscope_focus  (48.8 nm Z-Stack)",
    "nailgun_recoil  (0.60 N*s Preloaded Buffer)",
    "kdock_swap  (5-Bay 6-deg Cam Rack)",
    "estop_hold  (IEC Cat-0 0 W Worm Lock)",
)

JOINT_SLIDER_SPECS: tuple[tuple[str, float, float], ...] = (
    ("J1 Base Yaw", -170.0, 170.0),
    ("J2 Shoulder Pitch", -25.0, 130.0),
    ("J3 Elbow Pitch", -125.0, 105.0),
    ("J4 Wrist Pitch", -105.0, 105.0),
    ("J5 Wrist Yaw", -105.0, 105.0),
    ("J6 Coaxial Roll", -180.0, 180.0),
)

HOME_Q_DEG: tuple[float, float, float, float, float, float] = (
    0.0,
    52.0,
    -76.0,
    -18.0,
    0.0,
    0.0,
)


class ViewerPlugin(plugin.ViewerPlugin):
  """TendoBrick v1.3.1 Universal Arm Control & Telemetry Panel."""

  # Class-level defaults survive in-place --hot_reload swaps cleanly
  mode_idx: int = 0
  adapter_idx: int = 0
  j1: float = HOME_Q_DEG[0]
  j2: float = HOME_Q_DEG[1]
  j3: float = HOME_Q_DEG[2]
  j4: float = HOME_Q_DEG[3]
  j5: float = HOME_Q_DEG[4]
  j6: float = HOME_Q_DEG[5]
  tsa_force_n: float = 15.0
  state: user_messages.TendoBrickStateSnapshot = (
      user_messages.TendoBrickStateSnapshot()
  )
  window_open: bool = True

  @messages.handler
  def on_state(self, snapshot: user_messages.TendoBrickStateSnapshot) -> None:
    self.state = snapshot
    if snapshot.mode in user_messages.SCENARIO_MODES:
      self.mode_idx = user_messages.SCENARIO_MODES.index(snapshot.mode)
    if snapshot.active_adapter in user_messages.ADAPTER_IDS:
      self.adapter_idx = user_messages.ADAPTER_IDS.index(
          snapshot.active_adapter
      )

  def _send_cmd(
      self,
      *,
      estop_pressed: bool = False,
      rearm_clicked: bool = False,
      trigger_recoil_pulse: bool = False,
  ) -> None:
    self.viewer.send_to_sim(
        user_messages.TendoBrickCmdEvent(
            mode=user_messages.SCENARIO_MODES[self.mode_idx],
            j1=self.j1,
            j2=self.j2,
            j3=self.j3,
            j4=self.j4,
            j5=self.j5,
            j6=self.j6,
            tsa_force_n=self.tsa_force_n,
            active_adapter=user_messages.ADAPTER_IDS[self.adapter_idx],
            estop_pressed=estop_pressed,
            rearm_clicked=rearm_clicked,
            trigger_recoil_pulse=trigger_recoil_pulse,
        )
    )

  def _build_safety_controls_gui(self) -> None:
    """Render IEC Cat-0 E-STOP (0 W Hold), REARM, and Reset controls."""
    st = self.state
    if st.estop_latched:
      status_text = "STATUS: E-STOP LATCHED  |  VM = 0.0 V  |  0.00 W WORM LOCK"
      status_col = imgui.Vec4(0.96, 0.28, 0.24, 1.0)
    else:
      status_text = (
          f"STATUS: ARMED  |  VM = {st.vm_motor_v:.1f} V  |"
          f"  {st.bus_current_a:.2f} A ({st.power_w:.1f} W)"
      )
      status_col = imgui.Vec4(0.24, 0.86, 0.44, 1.0)

    imgui.PushStyleColor(imgui.Col.Text, status_col)
    try:
      imgui.TextUnformatted(status_text)
    finally:
      imgui.PopStyleColor(1)

    # Big high-contrast red IEC Cat-0 E-STOP button
    imgui.PushStyleColor(imgui.Col.Button, imgui.Vec4(0.78, 0.10, 0.10, 1.0))
    imgui.PushStyleColor(
        imgui.Col.ButtonHovered, imgui.Vec4(0.92, 0.16, 0.16, 1.0)
    )
    imgui.PushStyleColor(
        imgui.Col.ButtonActive, imgui.Vec4(0.62, 0.06, 0.06, 1.0)
    )
    try:
      estop_hit = imgui.Button(
          "IEC Cat-0 E-STOP (0 W Hold)###EStopButton", imgui.Vec2(-1.0, 36.0)
      )
    finally:
      imgui.PopStyleColor(3)
    imgui.SetItemTooltip(
        "Immediately cuts VM_MOTOR to 0.0 V.\n"
        "J2/J3/J4/J5 single-start worms self-lock\n"
        "at 0.0 W with <0.5 mm static sag."
    )
    if estop_hit:
      self.mode_idx = user_messages.SCENARIO_MODES.index("estop_hold")
      self._send_cmd(estop_pressed=True)

    # REARM + Reset row in a clean 2-column stretch table
    tbl_flags = int(imgui.TableFlags.SizingStretchSame) | int(
        imgui.TableFlags.NoPadOuterX
    )
    if imgui.BeginTable("##safety_actions", 2, tbl_flags):
      try:
        imgui.TableNextRow()
        imgui.TableNextColumn()
        imgui.BeginDisabled(not st.estop_latched)
        try:
          imgui.PushStyleColor(
              imgui.Col.Button, imgui.Vec4(0.14, 0.56, 0.24, 1.0)
          )
          imgui.PushStyleColor(
              imgui.Col.ButtonHovered, imgui.Vec4(0.18, 0.68, 0.30, 1.0)
          )
          try:
            rearm_hit = imgui.Button(
                "REARM (11.8 V)###RearmButton", imgui.Vec2(-1.0, 0.0)
            )
          finally:
            imgui.PopStyleColor(2)
        finally:
          imgui.EndDisabled()
        if rearm_hit:
          self.mode_idx = 0
          self._send_cmd(rearm_clicked=True)

        imgui.TableNextColumn()
        if imgui.Button("Reset Home###ResetHomeButton", imgui.Vec2(-1.0, 0.0)):
          self.mode_idx = 0
          self.j1, self.j2, self.j3, self.j4, self.j5, self.j6 = HOME_Q_DEG
          self.tsa_force_n = 15.0
          self.viewer.send_to_sim(messages.ResetEvent())
      finally:
        imgui.EndTable()

  def _build_mode_and_tool_gui(self) -> None:
    """Render Scenario Mode, K-DOCK Adapter, and Forearm TSA Force controls."""
    flags = int(imgui.TableFlags.SizingStretchProp) | int(
        imgui.TableFlags.NoPadOuterX
    )
    if imgui.BeginTable("##mode_tool_table", 2, flags):
      try:
        imgui.TableSetupColumn(
            "Label", int(imgui.TableColumnFlags.WidthFixed)
        )
        imgui.TableSetupColumn(
            "Control", int(imgui.TableColumnFlags.WidthStretch), 1.0
        )

        # Scenario Mode Combo
        imgui.TableNextRow()
        imgui.TableNextColumn()
        imgui.AlignTextToFramePadding()
        imgui.TextUnformatted("Scenario Mode:")
        imgui.TableNextColumn()
        imgui.SetNextItemWidth(-1.0)
        mode_changed, new_mode_idx = imgui.Combo(
            "##scenario_mode", self.mode_idx, list(MODE_LABELS)
        )
        if mode_changed:
          self.mode_idx = new_mode_idx
          chosen = user_messages.SCENARIO_MODES[self.mode_idx]
          self._send_cmd(estop_pressed=(chosen == "estop_hold"))

        # Active K-DOCK Adapter Selector (T1-T5)
        adapter_items = [
            user_messages.ADAPTER_LABELS[aid]
            for aid in user_messages.ADAPTER_IDS
        ]
        imgui.TableNextRow()
        imgui.TableNextColumn()
        imgui.AlignTextToFramePadding()
        imgui.TextUnformatted("K-DOCK Tool:")
        imgui.TableNextColumn()
        imgui.SetNextItemWidth(-1.0)
        ad_changed, new_ad_idx = imgui.Combo(
            "##kdock_adapter", self.adapter_idx, adapter_items
        )
        if ad_changed:
          self.adapter_idx = new_ad_idx
          self._send_cmd()

        # Forearm TSA Booster Force (0-50 N)
        imgui.TableNextRow()
        imgui.TableNextColumn()
        imgui.AlignTextToFramePadding()
        imgui.TextUnformatted("TSA Force (N):")
        imgui.TableNextColumn()
        imgui.SetNextItemWidth(-1.0)
        tsa_changed, new_tsa = imgui.SliderFloat(
            "##tsa_force", self.tsa_force_n, 0.0, 50.0, "%.1f N"
        )
        if tsa_changed:
          self.tsa_force_n = new_tsa
          self._send_cmd()
      finally:
        imgui.EndTable()

    if user_messages.SCENARIO_MODES[self.mode_idx] == "nailgun_recoil":
      imgui.BeginDisabled(self.state.estop_latched)
      try:
        if imgui.Button(
            "Fire 0.60 N*s Nailgun Recoil Impulse###FireRecoilButton",
            imgui.Vec2(-1.0, 0.0),
        ):
          self._send_cmd(trigger_recoil_pulse=True)
      finally:
        imgui.EndDisabled()

  def _build_joint_sliders_gui(self) -> None:
    """Render aligned J1-J6 target angle sliders (deg)."""
    if not imgui.CollapsingHeader(
        "Joint Targets (J1-J6 deg)###JointSlidersHeader",
        int(imgui.TreeNodeFlags.DefaultOpen),
    ):
      return

    flags = int(imgui.TableFlags.SizingStretchProp) | int(
        imgui.TableFlags.NoPadOuterX
    )
    vals = [self.j1, self.j2, self.j3, self.j4, self.j5, self.j6]
    any_changed = False
    imgui.BeginDisabled(self.state.estop_latched)
    try:
      if imgui.BeginTable("##joint_sliders_table", 2, flags):
        try:
          imgui.TableSetupColumn(
              "Joint", int(imgui.TableColumnFlags.WidthFixed)
          )
          imgui.TableSetupColumn(
              "Slider", int(imgui.TableColumnFlags.WidthStretch), 1.0
          )
          for idx, (label, vmin, vmax) in enumerate(JOINT_SLIDER_SPECS):
            imgui.TableNextRow()
            imgui.TableNextColumn()
            imgui.AlignTextToFramePadding()
            imgui.TextUnformatted(label)
            imgui.TableNextColumn()
            imgui.SetNextItemWidth(-1.0)
            changed, new_val = imgui.SliderFloat(
                f"##joint_{idx}", vals[idx], vmin, vmax, "%.1f deg"
            )
            if changed:
              vals[idx] = new_val
              any_changed = True
        finally:
          imgui.EndTable()
    finally:
      imgui.EndDisabled()

    if any_changed:
      self.j1, self.j2, self.j3, self.j4, self.j5, self.j6 = vals
      # Dragging a slider switches cleanly into idle_home manual tracking
      if user_messages.SCENARIO_MODES[self.mode_idx] != "idle_home":
        self.mode_idx = 0
      self._send_cmd()

  def _build_telemetry_gui(self) -> None:
    """Render live TendoBrick v1.3.1 electrical, kinematic, and focus telemetry."""
    if not imgui.CollapsingHeader(
        "Live Telemetry (INA219 / AS5600 / TCP)###TelemetryHeader",
        int(imgui.TreeNodeFlags.DefaultOpen),
    ):
      return

    st = self.state
    flags = (
        int(imgui.TableFlags.BordersInnerH)
        | int(imgui.TableFlags.RowBg)
        | int(imgui.TableFlags.SizingStretchProp)
    )
    rows = (
        ("Mode", st.mode),
        ("Active Tool", st.active_adapter),
        ("VM Motor Rail", f"{st.vm_motor_v:.1f} V"),
        ("INA219 Bus Current", f"{st.bus_current_a:.3f} A"),
        ("Electrical Power", f"{st.power_w:.2f} W"),
        ("Forearm TSA Force", f"{st.tsa_force_n:.1f} N"),
        ("J6 Focus Z-Step", f"{st.j6_focus_nm:+.1f} nm  (48.8 nm/LSB)"),
        ("Recoil Carriage", f"{st.recoil_disp_mm:.2f} mm"),
        (
            "TCP (X, Y, Z)",
            f"({st.tcp_mm[0]:.1f}, {st.tcp_mm[1]:.1f}, {st.tcp_mm[2]:.1f}) mm",
        ),
        (
            "J1 / J2 / J3",
            f"{st.joint_deg[0]:.1f} / {st.joint_deg[1]:.1f} / {st.joint_deg[2]:.1f} deg",
        ),
        (
            "J4 / J5 / J6",
            f"{st.joint_deg[3]:.1f} / {st.joint_deg[4]:.1f} / {st.joint_deg[5]:.1f} deg",
        ),
        ("Sim Time", f"{st.sim_time:.2f} s"),
    )
    if imgui.BeginTable("##telemetry_table", 2, flags):
      try:
        imgui.TableSetupColumn(
            "Metric", int(imgui.TableColumnFlags.WidthFixed)
        )
        imgui.TableSetupColumn(
            "Value", int(imgui.TableColumnFlags.WidthStretch), 1.0
        )
        for metric, value in rows:
          imgui.TableNextRow()
          imgui.TableNextColumn()
          imgui.TextUnformatted(metric)
          imgui.TableNextColumn()
          imgui.TextUnformatted(value)
      finally:
        imgui.EndTable()

  @messages.handler
  def on_build_gui(self, event: messages.BuildGuiEvent) -> None:
    del event
    if not self.window_open:
      return
    imgui.SetNextWindowSize(imgui.Vec2(370.0, 620.0), int(imgui.Cond.FirstUseEver))
    expanded, self.window_open = imgui.Begin(
        "TendoBrick v1.3.1 Control###TendoBrickControlWindow",
        self.window_open,
    )
    try:
      if not expanded:
        return
      self._build_safety_controls_gui()
      imgui.Separator()
      self._build_mode_and_tool_gui()
      imgui.Separator()
      self._build_joint_sliders_gui()
      imgui.Separator()
      self._build_telemetry_gui()
    finally:
      imgui.End()
