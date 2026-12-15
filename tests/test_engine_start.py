"""`run()` calls `start()`, and so may whoever built the engine first (the
end-to-end harness does). A second pass recovered the book on top of
itself and overwrote the recovery report that had already been read.
Start happens once per engine."""

from mt5trader.coordinator import Coordinator


def test_a_second_start_runs_nothing_and_keeps_the_report(config, legs):
    engine = Coordinator(config, legs, sleep=lambda s: None)
    first = engine.start()
    report = engine.recovery
    passes = []
    engine.recover = lambda: passes.append('again')
    engine.sweep_pendings = lambda when: passes.append('sweep')
    assert engine.start() is first
    assert passes == []
    assert engine.recovery is report


def test_CONTROL_a_fresh_engine_does_sweep_and_recover(config, legs):
    engine = Coordinator(config, legs, sleep=lambda s: None)
    passes = []
    real_recover, real_sweep = engine.recover, engine.sweep_pendings
    engine.recover = lambda: passes.append('recover') or real_recover()
    engine.sweep_pendings = (lambda when: passes.append('sweep')
                             or real_sweep(when))
    engine.start()
    assert passes == ['sweep', 'recover']
