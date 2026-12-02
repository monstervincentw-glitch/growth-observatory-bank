import sys
from pathlib import Path
from unittest.mock import patch
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'portfolio_portal'))
import manual_refresh as manual
import showcase_api as api

def test_cross_tab_cooldown_stops_repeat_reads_and_recovers():
    with patch.dict(manual.LAST, {}, clear=True):
        assert manual.claim('private', 100) == 0
        assert manual.claim('private', 101) == 59
        assert manual.claim('private', 159.5) == 1
        assert manual.claim('private', 160) == 0

def test_manual_projection_bypasses_cache_but_repeated_click_makes_no_read():
    with patch.dict(manual.LAST, {}, clear=True), patch.object(api,'_cache',{'schema':1,'old':True}), patch.object(api,'_cache_at',1e20), patch.object(api,'read_projection',return_value={'schema':1,'fresh':True}) as read:
        assert api.cached_projection()['old'] is True
        assert api.cached_projection(force=True)['fresh'] is True
        with pytest.raises(api.RefreshCooldown):
            api.cached_projection(force=True)
        assert read.call_count == 1

def test_failed_read_still_has_cooldown_and_keeps_previous_cache():
    old = {'schema':1,'old':True}
    with patch.dict(manual.LAST, {}, clear=True), patch.object(api,'_cache',old), patch.object(api,'_cache_at',1e20), patch.object(api,'read_projection',side_effect=RuntimeError('source')) as read:
        with pytest.raises(RuntimeError): api.cached_projection(force=True)
        with pytest.raises(api.RefreshCooldown): api.cached_projection(force=True)
        assert api.cached_projection() is old
        assert read.call_count == 1
