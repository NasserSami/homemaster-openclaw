---
name: "cast-news"
description: "Cast a live news stream (CBC News Network or CityNews Toronto) to the Living Room Chromecast via Home Assistant, falling back to the Samsung TV when it is offline. Use when Sami asks to put on the news, cast CBC, play CityNews, or stop the news. CP24 cannot be cast (Bell Media DRM); CityNews Toronto is the free GTA alternative."
metadata:
  openclaw:
    requires:
      bins:
        - curl
      env:
        - HA_TOKEN
---

# Cast News (merged from cast-cbc-news + cast-citynews on 2026-10-28)

Target: `media_player.living_room_chromecast` (standard Chromecast). Never `living_room_chromecast_2` (Google TV, returns 500 on play_media).

## Streams

| Channel | URL | Notes |
|---|---|---|
| CBC News Network | `https://amg00788-cbc-amg00788c4-xumo-us-3045.playouts.now.amagi.tv/master.m3u8` | Xumo/Amagi repackage, verified playing on the Chromecast 2026-11-02 (the Tubi `aegis-cloudfront-1.tubi.video/c71ce9b6...` feed is dead, 404 since 2026-11-02) |
| CityNews Toronto | `https://citynewsregional.akamaized.net/hls/live/1024052/Regional_Live_7/master.m3u8` | Rogers/Akamai, 720p59, no DRM, no geo-block |

Pick CBC when Sami says "the news" or "CBC"; CityNews when he says "CityNews", "Toronto news" or asks for CP24 (explain CP24 cannot be cast).

## Cast

```bash
curl -s -X POST -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" \
  -d '{"entity_id": "media_player.living_room_chromecast", "media_content_id": "<STREAM URL>", "media_content_type": "video/mp4"}' \
  http://192.168.1.x:8123/api/services/media_player/play_media
```

## Verify (always, a 200 on the URL is not proof of playback)

```bash
curl -s -H "Authorization: Bearer $HA_TOKEN" http://192.168.1.x:8123/api/states/media_player.living_room_chromecast \
  | python3 -c "import sys,json; s=json.load(sys.stdin); print('State:', s['state'], '| App:', s['attributes'].get('app_name',''))"
```
Expected: `State: playing | App: Default Media Receiver`. If it stays `idle`, try the other channel or a backup URL and tell Sami which one is playing.

## Fallback: Chromecast `unavailable` (cast straight to the Samsung TV)

If the Chromecast is `unavailable`, or stays that way after a play attempt, use this instead and tell Sami it went to the TV directly. The TV's DLNA player drops HLS links after a few seconds, so `news-relay.service` (`scripts/news_relay.py`, LAN port 7890) remuxes the stream to MPEG-TS. It idles without ffmpeg until the TV connects.

1. Check `media_player.tv_living_room_tv`. If it is `unavailable`, the TV is off: run `media_player.turn_on` on `media_player.living_room_tv` (SmartThings, never the DLNA entity), then wait until the DLNA entity leaves `unavailable`.
2. Play `http://192.168.1.x:7890/cbc.ts` or `http://192.168.1.x:7890/citynews.ts`:
```bash
curl -s -X POST -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" \
  -d '{"entity_id": "media_player.tv_living_room_tv", "media_content_id": "http://192.168.1.x:7890/cbc.ts", "media_content_type": "video/mpeg"}' \
  http://192.168.1.x:8123/api/services/media_player/play_media
```
3. Verify after 20 seconds: `media_player.tv_living_room_tv` is `playing` and `media_position` is advancing. If not, check `systemctl --user status news-relay`.

The relay has its own stream URLs: when a stream URL in this skill changes, update `STREAMS` in `scripts/news_relay.py` and restart the service. It pulls a variant playlist, not `master.m3u8`.

## Stop

```bash
curl -s -X POST -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" \
  -d '{"entity_id": "media_player.living_room_chromecast"}' http://192.168.1.x:8123/api/services/media_player/media_stop
```
For the fallback, send the same `media_stop` to `media_player.tv_living_room_tv`.

## Backup URLs
- CBC: none verified right now; search iptv-org (below). Dead: the Tubi `aegis-cloudfront-1.tubi.video` feed (404 since 2026-11-02), the old `cbcrclinear-tor.akamaized.net` feed (404 since 2026-07-10). `d2ny9lo79ujali.cloudfront.net/CBC_News_International.m3u8` returns 200 but the Chromecast never plays it.
- CityNews Calgary `.../1024053/Regional_Live_8/master.m3u8`, Vancouver `.../1024054/Regional_Live_9/master.m3u8`.
- If CBC breaks for good, look for a current link at https://iptv-org.github.io/iptv/countries/ca.m3u and verify with the check above before trusting it.
