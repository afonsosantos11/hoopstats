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
    { id: 1, event_count: 1, duration_s: 4, team_id: 1, suggested_player_id: 10, suggested_number: '11', suggested_confidence: 0.8, segments: [] },
    { id: 2, event_count: 1, duration_s: 4, team_id: 2, suggested_player_id: 20, suggested_number: '11', suggested_confidence: 0.9, segments: [] },
    { id: 3, event_count: 1, duration_s: 4, team_id: null, suggested_player_id: null, suggested_number: null, suggested_confidence: null, segments: [] },
  ];
  app.state.reads = [
    { id: 1, track_id: 1, number: '11', confidence: 0.8, at_s: 1 },
    { id: 2, track_id: 2, number: '11', confidence: 0.9, at_s: 1 },
    { id: 3, track_id: 3, number: '11', confidence: 0.9, at_s: 1 },
  ];
  const html = app.identityCard();
  assert.match(html, /Suggested: Ana \(#11\)/);
  assert.match(html, /Suggested: Bea \(#11\)/);
  assert.equal((html.match(/Suggested:/g) || []).length, 2);
  assert.match(html, /data-change="track-player"[^>]*data-lazy-roster="1"/);
  assert.doesNotMatch(html, /data-change="track-player"[^>]*>[^<]*<option value="10" selected/);
  assert.match(html, /data-act="use-suggestion" data-track="1" data-player="10"/);
  assert.match(html, /data-act="use-suggestion" data-track="2" data-player="20"/);
  assert.equal((html.match(/data-act="use-suggestion"/g) || []).length, 2);
});

test('assigned tracks hide existing suggestions', () => {
  const app = loadApp();
  app.state.game.home_team_id = 1;
  app.state.game.away_team_id = 2;
  app.state.teams = [
    { id: 1, name: 'Home', players: [{ id: 10, team_id: 1, name: 'Ana', number: '11' }] },
  ];
  app.state.identityTotal = 1;
  app.state.tracks = [
    {
      id: 1, event_count: 1, duration_s: 4, team_id: 1,
      suggested_player_id: 10, suggested_number: '11', suggested_confidence: 0.8,
      segments: [{ id: 7, track_id: 1, start_s: 0, end_s: 4, player_id: 10 }],
    },
  ];
  const html = app.identityCard();
  assert.doesNotMatch(html, /Suggested:/);
  assert.doesNotMatch(html, /data-act="use-suggestion"/);
});

test('use-suggestion button is disabled while the track assignment is in flight', () => {
  const app = loadApp();
  app.state.game.home_team_id = 1;
  app.state.game.away_team_id = 2;
  app.state.teams = [
    { id: 1, name: 'Home', players: [{ id: 10, team_id: 1, name: 'Ana', number: '11' }] },
    { id: 2, name: 'Away', players: [{ id: 20, team_id: 2, name: 'Bea', number: '11' }] },
  ];
  app.state.identityTotal = 2;
  app.state.tracks = [
    { id: 1, event_count: 1, duration_s: 4, team_id: 1, suggested_player_id: 10, suggested_number: '11', suggested_confidence: 0.8, segments: [] },
    { id: 2, event_count: 1, duration_s: 4, team_id: 2, suggested_player_id: 20, suggested_number: '11', suggested_confidence: 0.9, segments: [] },
  ];
  app.state.reads = [
    { id: 1, track_id: 1, number: '11', confidence: 0.8, at_s: 1 },
    { id: 2, track_id: 2, number: '11', confidence: 0.9, at_s: 1 },
  ];
  app.state.inflight['track:1'] = true;
  const html = app.identityCard();
  assert.match(html, /data-act="use-suggestion" data-track="1" data-player="10" disabled/);
  assert.match(html, /data-act="use-suggestion" data-track="2" data-player="20" aria-label/);
});
