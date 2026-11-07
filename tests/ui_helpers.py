"""Wait only in tests; production UI always polls futures without blocking."""
def finish_history(app):
    for _ in range(5):
        try:task=app.session_state['accumulation_history_task']
        except KeyError:return app
        task['future'].result(timeout=30)
        app.run(timeout=20)
        assert not app.exception
    raise AssertionError('Historical refresh did not settle')
