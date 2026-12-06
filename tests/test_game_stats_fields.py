"""Per-game stat fields: game log, box score, and play-by-play."""

import json
from unittest.mock import patch

import pytest
from mcp.types import TextContent

from nba_mcp_server.server import (
    NBA_LIVE_API,
    NBA_STATS_API,
    _did_not_play,
    get_box_score,
    get_play_by_play,
    get_player_stats,
)


def _as_json(result: list[TextContent]) -> dict:
    assert len(result) == 1
    return json.loads(result[0].text)


GAMELOG_HEADERS = [
    "SEASON_ID", "Player_ID", "Game_ID", "GAME_DATE", "MATCHUP", "WL", "MIN",
    "FGM", "FGA", "FG_PCT", "FG3M", "FG3A", "FG3_PCT", "FTM", "FTA", "FT_PCT",
    "OREB", "DREB", "REB", "AST", "STL", "BLK", "TOV", "PF", "PTS", "PLUS_MINUS",
    "VIDEO_AVAILABLE",
]
GAMELOG_ROW = [
    "22026", 1630552, "0022601202", "Dec 04, 2026", "ATL vs. PHI", "W", 34,
    8, 13, 0.615, 0, 2, 0.0, 7, 9, 0.778,
    2, 7, 9, 6, 0, 0, 3, 1, 23, 9,
    1,
]


class TestGameLogFields:
    @pytest.mark.asyncio
    async def test_game_log_includes_threes_turnovers_and_shooting(self):
        data = {"resultSets": [{"headers": GAMELOG_HEADERS, "rowSet": [GAMELOG_ROW]}]}
        with patch("nba_mcp_server.server.fetch_nba_data") as mock_fetch:
            mock_fetch.return_value = data
            payload = _as_json(await get_player_stats(player="1630552", stat_type="game_log", season="2026-27"))

        game = payload["data"]["games"][0]
        assert game["date"] == "Dec 04, 2026"
        assert game["pts"] == 23
        assert game["game_id"] == "0022601202"
        assert game["fg3m"] == 0
        assert game["fg3a"] == 2
        assert game["tov"] == 3
        assert game["stl"] == 0
        assert game["blk"] == 0
        assert (game["fgm"], game["fga"]) == (8, 13)
        assert (game["ftm"], game["fta"]) == (7, 9)
        assert game["plus_minus"] == 9

    @pytest.mark.asyncio
    async def test_game_log_omits_columns_the_api_does_not_send(self):
        headers = ["GAME_DATE", "MATCHUP", "WL", "MIN", "REB", "AST", "PTS"]
        row = ["Dec 04, 2026", "ATL vs. PHI", "W", 34, 9, 6, 23]
        with patch("nba_mcp_server.server.fetch_nba_data") as mock_fetch:
            mock_fetch.return_value = {"resultSets": [{"headers": headers, "rowSet": [row]}]}
            payload = _as_json(await get_player_stats(player="1630552", stat_type="game_log", season="2026-27"))

        game = payload["data"]["games"][0]
        assert game["pts"] == 23
        assert "tov" not in game
        assert "fg3m" not in game


def _live_player(name, minutes, **stats):
    base = {
        "minutes": minutes, "points": 0, "reboundsTotal": 0, "reboundsOffensive": 0,
        "reboundsDefensive": 0, "assists": 0, "steals": 0, "blocks": 0, "turnovers": 0,
        "fieldGoalsMade": 0, "fieldGoalsAttempted": 0, "threePointersMade": 0,
        "threePointersAttempted": 0, "freeThrowsMade": 0, "freeThrowsAttempted": 0,
        "foulsPersonal": 0, "plusMinusPoints": 0,
    }
    base.update(stats)
    return {"name": name, "personId": 1, "statistics": base}


class TestBoxScoreFields:
    @pytest.mark.asyncio
    async def test_live_box_score_includes_threes_and_turnovers_and_skips_dnp(self):
        live = {
            "game": {
                "homeTeam": {
                    "teamName": "Hawks", "score": 107,
                    "players": [
                        _live_player("Jalen Johnson", "PT33M47.00S", points=23, threePointersMade=0,
                                     threePointersAttempted=2, turnovers=3, fieldGoalsMade=8,
                                     fieldGoalsAttempted=13),
                        _live_player("Bench Guy", "PT00M00.00S"),
                    ],
                },
                "awayTeam": {
                    "teamName": "76ers", "score": 98,
                    "players": [_live_player("Tyrese Maxey", "PT39M34.00S", points=15, threePointersMade=3,
                                             turnovers=2)],
                },
            }
        }
        with patch("nba_mcp_server.server.fetch_nba_data") as mock_fetch:
            mock_fetch.return_value = live
            payload = _as_json(await get_box_score(game_id="0022601202"))

        hawks = payload["data"]["teams"]["Hawks"]
        assert [p["name"] for p in hawks] == ["Jalen Johnson"]  # DNP row filtered out
        jj = hawks[0]
        assert jj["fg3m"] == 0 and jj["fg3a"] == 2
        assert jj["tov"] == 3
        assert (jj["fgm"], jj["fga"]) == (8, 13)
        maxey = payload["data"]["teams"]["76ers"][0]
        assert maxey["fg3m"] == 3 and maxey["tov"] == 2


class TestDidNotPlay:
    @pytest.mark.parametrize("value", ["PT00M00.00S", "PT0M0S", "0:00", "00:00", "", None, "N/A", "0"])
    def test_zero_minutes(self, value):
        assert _did_not_play(value) is True

    @pytest.mark.parametrize("value", ["PT33M47.00S", "PT00M12.00S", "12:34", "0:07", "34"])
    def test_played(self, value):
        assert _did_not_play(value) is False


def _action(n, period, desc, home="0", away="0", **extra):
    a = {"actionNumber": n, "period": period, "clock": "PT11M00.00S", "description": desc,
         "scoreHome": home, "scoreAway": away, "actionType": "x", "teamTricode": "ATL", "personId": 1}
    a.update(extra)
    return a


class TestPlayByPlay:
    @pytest.mark.asyncio
    async def test_uses_live_feed_and_filters_periods(self):
        live = {"game": {"gameId": "0022601202", "actions": [
            _action(1, 1, "Period Start"),
            _action(2, 1, "J. Johnson 3PT Jump Shot (3 PTS)", home="3"),
            _action(3, 2, "J. Johnson bad pass TURNOVER (1 TO)"),
        ]}}

        async def fake_fetch(url, params=None):
            assert "playbyplayv2" not in url
            return live if url.startswith(NBA_LIVE_API) else None

        with patch("nba_mcp_server.server.fetch_nba_data", side_effect=fake_fetch):
            payload = _as_json(await get_play_by_play(game_id="0022601202", start_period=1, end_period=1))

        data = payload["data"]
        assert data["source"] == "live"
        assert data["total_plays"] == 2
        assert [p["description"] for p in data["plays"]][1] == "J. Johnson 3PT Jump Shot (3 PTS)"
        assert data["plays"][1]["score_home"] == "3"

    @pytest.mark.asyncio
    async def test_falls_back_to_playbyplayv3(self):
        v3 = {"game": {"gameId": "0022601202", "actions": [_action(1, 1, "Maxey Free Throw 1 of 2 (1 PTS)", away="1")]}}
        calls = []

        async def fake_fetch(url, params=None):
            calls.append(url)
            if url == f"{NBA_STATS_API}/playbyplayv3":
                return v3
            return None

        with patch("nba_mcp_server.server.fetch_nba_data", side_effect=fake_fetch):
            payload = _as_json(await get_play_by_play(game_id="0022601202"))

        assert payload["data"]["source"] == "stats_api_v3"
        assert payload["data"]["plays"][0]["score"] == "1 - 0"
        assert not any("playbyplayv2" in u for u in calls)
