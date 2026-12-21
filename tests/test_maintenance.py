"""Small gate tests plus the real PostgreSQL single-instance lease."""
import asyncio

import pytest

from app.bootstrap import application_database
from app.modules.maintenance import MaintenanceBusy, MaintenanceGate


def test_restore_drains_all_inflight_requests_and_rejects_new_ones():
    async def scenario():
        gate = MaintenanceGate()
        exclusive_started = asyncio.Event()
        async def restore():
            async with gate.restore():
                exclusive_started.set()
                async with asyncio.timeout(1):
                    await asyncio.sleep(0)
        async with gate.request():
            task = asyncio.create_task(restore())
            await asyncio.sleep(0)
            assert gate.exclusive and not exclusive_started.is_set()
            with pytest.raises(MaintenanceBusy):
                async with gate.request():
                    pytest.fail("A new API request was admitted")
            with pytest.raises(MaintenanceBusy):
                async with gate.restore():
                    pytest.fail("An overlapping restore was admitted")
        await task
        assert exclusive_started.is_set() and not gate.exclusive
        async with gate.request():
            pass
        gate.recovery = True
        with pytest.raises(MaintenanceBusy):
            async with gate.request():
                pytest.fail("An unresolved recovery admitted writes")
    asyncio.run(scenario())


def test_second_web_instance_cannot_prepare_same_database(monkeypatch):
    import os
    from uuid import uuid4
    from app.database import create_pool

    if os.getenv("ELIB_TEST_ISOLATED_PG") != "1" or os.getenv("DB_HOST") != "127.0.0.1":
        pytest.skip("Only run on an isolated loopback PostgreSQL cluster")
    name = "elib_guard_" + uuid4().hex
    monkeypatch.setenv("APP_MODE", "demo")
    monkeypatch.setenv("DB_NAME", name)

    async def scenario():
        control = await create_pool("postgres")
        try:
            async with application_database():
                with pytest.raises(RuntimeError, match="обслуживается другим процессом"):
                    async with application_database():
                        pytest.fail("A second process obtained the lease")
            async with application_database():
                pass
        finally:
            await control.execute(f'DROP DATABASE IF EXISTS "{name}_demo"')
            await control.close()
    asyncio.run(scenario())
