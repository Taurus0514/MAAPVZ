"""宿主以 actions 启动并注册动作。编辑器只导入 agent.actions 下的作业数据。"""

__all__ = [
    'BatchSwipe',
    'RunAndBack',
    'AutoPlayManager',
    'AutoPlaySelectLevel',
    'AutoPlayBattle',
    'ZenGardenDedup',
]


def _load_actions():
    global BatchSwipe, RunAndBack, AutoPlayBattle, AutoPlayManager, AutoPlaySelectLevel, ZenGardenDedup
    from .batch_swipe import BatchSwipe
    from .run_and_back import RunAndBack
    from .zen_garden_dedup import ZenGardenDedup
    from .AutoPlay import registration as _auto_play_registration
    from .AutoPlay import AutoPlayBattle, AutoPlayManager, AutoPlaySelectLevel
    # 刷胜场/金币的 FarmWinsAndCoins 只在导入本模块时注册，缺这行会报 Action is null。
    from .get_gold_coins import manager as _farm_manager  # noqa: F401


def __getattr__(name):
    if name not in __all__:
        raise AttributeError(name)
    _load_actions()
    return globals()[name]


if __name__ == "actions":
    _load_actions()