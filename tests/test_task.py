from codelamp.task import Task


def test_prefers_names_that_look_like_code() -> None:
    task = Task.parse("The session dies\n\nCalling refreshToken with max_age does nothing")
    assert task.title == "The session dies"
    assert set(task.keywords[:2]) == {"refreshToken", "max_age"}


def test_drops_hidden_template_text() -> None:
    assert "contributing" not in Task.parse("Crash <!-- read contributing\nguide --> here").text


def test_matches_files_named_in_a_stack_trace() -> None:
    task = Task.parse('File "/usr/lib/python3/site-packages/auth/session.py", line 3')
    assert task.names_file("auth/session.py")
    assert not task.names_file("other/session.py")
    assert not task.names_file("my_auth/session.py")


def test_short_mention_matches_whole_names_only() -> None:
    task = Task.parse("bug in session.py")
    assert task.names_file("auth/session.py")
    assert not task.names_file("auth/old_session.py")
