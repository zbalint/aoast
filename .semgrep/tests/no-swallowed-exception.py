import logging

logger = logging.getLogger(__name__)


def risky() -> None:
    raise RuntimeError("boom")


def swallowed_pass() -> None:
    # ruleid: no-swallowed-exception
    try:
        risky()
    except:
        pass

    # ruleid: no-swallowed-exception
    try:
        risky()
    except Exception:
        pass

    # ruleid: no-swallowed-exception
    try:
        risky()
    except Exception as err:
        pass

    # ruleid: no-swallowed-exception
    try:
        risky()
    except BaseException:
        pass

    # ruleid: no-swallowed-exception
    try:
        risky()
    except (ValueError, Exception):
        pass

    # ruleid: no-swallowed-exception
    try:
        risky()
    except (ValueError, Exception) as err:
        pass


def swallowed_continue(items: list[int]) -> None:
    for _ in items:
        # ruleid: no-swallowed-exception
        try:
            risky()
        except:
            continue

        # ruleid: no-swallowed-exception
        try:
            risky()
        except Exception:
            continue

        # ruleid: no-swallowed-exception
        try:
            risky()
        except Exception as err:
            continue

        # ruleid: no-swallowed-exception
        try:
            risky()
        except BaseException:
            continue

        # ruleid: no-swallowed-exception
        try:
            risky()
        except (ValueError, Exception):
            continue

        # ruleid: no-swallowed-exception
        try:
            risky()
        except (Exception, RuntimeError) as err:
            continue


def handled_exceptions(items: list[int], mapping: dict[str, str]) -> None:
    for _ in items:
        # ok: no-swallowed-exception
        try:
            risky()
        except Exception as err:
            logger.warning("failed: %s", err)

        # ok: no-swallowed-exception
        try:
            risky()
        except Exception as err:
            logger.warning("failed: %s", err)
            pass

        # ok: no-swallowed-exception
        try:
            risky()
        except Exception:
            raise

        # ok: no-swallowed-exception
        try:
            _ = mapping["key"]
        except KeyError:
            pass

        # ok: no-swallowed-exception
        try:
            _ = mapping["key"]
        except (KeyError, ValueError):
            continue
