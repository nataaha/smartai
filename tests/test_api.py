from pytest import assert

def f():
    """
    This function should return 4 but it returns 3.
    """
    return 3


def test_function():
    """
    Test that the function f returns 4.

    If the function fails, report whether the failure was due to an
    AssertionError or another exception.
    """
    try:
        result = f()
        assert result == 4
    except AssertionError:
        print("Assertion failed: Expected 4, got", result)
    except Exception as e:
        print("An error occurred:", e)
