// Frontend unit tests for jersey-read suggestions on the Setup identity card.
// Run with: node --test tests/js/
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadApp } from './app_harness.mjs';

test('identity tracks show a team-aware jersey suggestion without assigning players', () => {
  const app = loadApp();
  app.state.game.home_team_id = 1;
  app.state.game.away_team_id = 2;
  app.state.teams = [
    { id: 1, name: 'Home', players: [{ id: 10, team_id: 1, name: 'Ana', number: '11' }] },
    { id: 2, name: 'Away', players: [{ id: 20, team_id: 2, name: 'Bea', number: '11' }] },
  ];
  app.state.identityTotal = 3;
  app.state.tracks = [
    { id: 1, event_count: 1, duration_s: 4, team_id: 1, segments: [] },
    { id: 2, event_count: 1, duration_s: 4, team_id: 2, segments: [] },
    { id: 3, event_count: 1, duration_s: 4, team_id: null, segments: [] },
  ];
  app.state.reads = [
    { id: 1, track_id: 1, number: '11', confidence: 0.7, at_s: 1 },
    { id: 2, track_id: 2, number: '11', confidence: 0.9, at_s: 1 },
    { id: 3, track_id: 3, number: '11', confidence: 0.9, at_s: 1 },
  ];
  const html = app.identityCard();
  assert.match(html, /Suggested: Ana \(#11\)/);
  assert.match(html, /Suggested: Bea \(#11\)/);
  assert.equal((html.match(/Suggested:/g) || []).length, 2);
  assert.match(html, /data-change="track-player"[^>]*data-lazy-roster="1"/);
  assert.doesNotMatch(html, /data-change="track-player"[^>]*>[^<]*<option value="10" selected/);
});
