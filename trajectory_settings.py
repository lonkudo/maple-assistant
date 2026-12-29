"""Session-scoped, bounded settings for the optional cursor trajectory."""
from __future__ import annotations

import random

DEFAULTS = {
    "entry_lateral": 2.0, "tracking_lateral": 0.5, "filter_deadband": 3.0,
    "near_weight": 0.35, "curve_ratio": 0.08, "curve_cap": 32.0,
    "retarget_goal": 60.0, "retarget_cursor": 40.0, "delay_ms": 30.0,
    "live_speed": 2400.0, "video_speed": 2000.0,
    "live_deadband": 2.0, "video_deadband": 6.0,
}
RANGES = {
    "entry_lateral": (1.5, 2.5), "tracking_lateral": (0.3, 0.7),
    "filter_deadband": (2.0, 4.0), "near_weight": (0.30, 0.45),
    "curve_ratio": (0.06, 0.10), "curve_cap": (24.0, 36.0),
    "retarget_goal": (50.0, 70.0), "retarget_cursor": (30.0, 45.0),
    "delay_ms": (15.0, 30.0), "live_speed": (2000.0, 2600.0),
    "video_speed": (1800.0, 2200.0), "live_deadband": (1.5, 2.5),
    "video_deadband": (5.0, 7.0),
}
def roll():
    return {key: round(random.uniform(*bounds), 2) for key, bounds in RANGES.items()}

def describe(p):
    return ("点击重新随机参数（下次开始生效）\n"
        f"初始/跟随横移上限：{p['entry_lateral']:.2f}/{p['tracking_lateral']:.2f} 像素/次\n"
        f"目标过滤：{p['filter_deadband']:.2f} 像素；平滑权重：{p['near_weight']:.2f}\n"
        f"弧度比例：{p['curve_ratio']:.0%}；弧度上限：{p['curve_cap']:.1f} 像素\n"
        f"重启弧线：目标 {p['retarget_goal']:.1f} / 鼠标 {p['retarget_cursor']:.1f} 像素\n"
        f"随机延迟：0~{p['delay_ms']:.1f} 毫秒\n"
        f"速度上限：实战 {p['live_speed']:.0f} / 视频 {p['video_speed']:.0f} 像素/秒\n"
        f"停止距离：实战 {p['live_deadband']:.1f} / 视频 {p['video_deadband']:.1f} 像素")
