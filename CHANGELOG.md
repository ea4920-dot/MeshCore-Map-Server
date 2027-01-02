# Changelog

## Unreleased

- Coverage Map can show two-way checks from active wardriving: where repeaters could hear the driver, where the driver only heard them, where nobody answered, and likely dead spots after three unanswered tries.
- The key for two-way checks says what each colour means, and why a dead stretch of road can stay purple. Tapping a colour hides or shows it.
- Two-way checks follow the chosen drive and period, like the reception dots. They used to show every drive.
- Two-way checks are pins with a symbol each, instead of rings that differed only in colour.
- A repeater's reply to an active check names it exactly, so those receptions no longer need matching by distance.

- Repeater Planner lists the stretches of road most worth driving again: weak places among good ones, and places a newer repeater probably covers. Selecting one outlines its squares on the map.
- Repeater Planner sets aside weak places that a repeater added since the last drive probably covers, shown in blue as needing a drive. Only a repeater that drives have heard in at least six places counts, at the strength they measured.
- The map records when a repeater is new or has moved.
- The page always shows the version that is running, and browsers fetch changed files after every update.

- The Repeater Planner's map and comparison list show only repeaters that still exist, so the "activity unverified" notes are gone.
- The likely reach line is thin and stays the same width at every zoom. It used to get thicker as you zoomed in.

- Repeater Planner knows every working repeater near the area you draw, not just the few heard on drives. It no longer suggests a place beside one, and can offer a repeater kingnode hears live as the link.
- Repeaters that have gone no longer count when planning: those no longer listed, or not reported for a month, unless kingnode still hears them. They stay in the directory so old drives can still be read.
- Planner, Site Assessment and coverage pictures use the repeaters nearest the chosen place. Before, they used the ones nearest the middle of the terrain, and GPS track points used up most of the drive data they read.

- Repeaters update all the time instead of once a day: those kingnode hears live arrive within about a minute, and the full UK list refreshes every 6 hours. Open maps pick up the changes by themselves.
- `/api/repeaters/directory?since=` sends only what changed, so the WarDriver app can check every minute.

- Repeater Planner and Site Assessment open on the area covered by the uploaded terrain and stay within it. Places outside are greyed out and cannot be chosen. The Coverage Map still goes anywhere, with a faint line where the terrain ends. The limit follows the terrain files.

- `/api/observations` now requires the upload token, because it returns timestamped driving tracks. The website and WarDriver do not use it.
- A token containing non-ASCII characters now returns 401 instead of a server error.
- The Site Assessment tab has a label again on narrow phones.
- Install instructions and the supplied compose file now use the `v0.9.0` image and describe uploaded-terrain activation.
- Image builds are Intel/AMD only by default, with ARM as an option, and reuse compiled code between runs.

- Short repeater IDs are now resolved using distance and repeaters already heard by a longer ID on at least two days. Matches made this way are labelled "ID and distance"; less certain ones are "possible" and are not counted. Stored receptions are unchanged, so old surveys benefit too.
- Location estimates and location confirmation still use unique IDs only.
- Repeaters listed at 0,0 are treated as having no position.
- Weak signal is judged on SNR (-5 dB or lower), with RSSI used only when SNR is missing.

- Site Assessment now shows predicted signal as a smooth coloured picture covering its full reach (up to 80 km), with a legend and an outline of dependable coverage. The full terrain-only coverage is always drawn. Choosing an open or high spot, or a house or in-town site, draws a line around the likely reach, based on real drives past similar repeaters. Areas without terrain data are striped. The older comparison squares are now optional.

- Repeater filter: each chosen repeater has its own colour, dots stay solid, overlap rings are small and no longer pile up, chosen repeaters are labelled individually, and repeaters sharing a name show part of their ID.

- Coverage Map shows every drive by default. The D1, C3 and "legacy" labels and the tick box are gone; no data was removed and repeater location confirmation still uses survey IDs.
- Changing the period or drive keeps the map view and the chosen repeaters. New drives appear within about a minute without reloading.
- Square and overlap totals no longer change with zoom. Escape closes the repeater list.
- Changing height or antenna on the Planner or Site page clears results calculated with the old settings.

- Repeater Planner now suggests high places that would give good signal (-110 dBm or better) where drives found it weak. Places not driven earn no credit, and predictions are reduced by the loss measured at real repeaters of the same site type.
- The planner shows driven squares and the coverage picture for the chosen site. The older 1 km comparison squares are optional.
- Coverage pictures let roads and place names show through, with a colour strength slider and a thinner, tidier outline.
- The likely reach line is always drawn around the chosen site, even when small. Plainer wording when a comparison is only partly complete.
- Site Assessment zooms a full level per step, like the other maps, and Coverage Map dots draw faster.
- Faster zooming on the Coverage Map: only dots near the view are drawn, and totals are not recalculated on every zoom.
- All three maps now move like the live mesh map on kingnode.uk: they follow the mouse wheel, trackpad or fingers and stop exactly where you leave them, at any zoom, and glide after a flick. Dots stay one size while zooming. Phones load the map while it is moving. The "reduce motion" setting turns the movement effects off.
- Map data is sent compressed, about a tenth of the size, so the Coverage Map opens faster.

## v0.9.0 (2026-12-15)

- Merged the CRC-Covlib native RF engine, terrain administration and Site Assessment into `main`.

## v0.8.0 (2026-12-15)

- Rebranded to kingnode map, with the kingnode.uk colours.
- Reception map shows dots only; the Heatmap and Both layers were removed.
- Heard repeaters use short-ID tags and group into numbered circles when zoomed out.
- Coverage confidence offers 1 km, 500 m or 250 m squares.

## v0.4.0-rc1 (unreleased)

- Full CRC-Covlib P.1812 integration for AMD64 and ARM64.
- Native points-grid repeater planning and fast-area coverage assessment.
- Request-scoped simulation reuse, bounded budgets and explicit uncertainty reporting.
- Native and legacy RF profiles, with legacy rollback retained.
- Dedicated network-aware Site Assessment integration.
- Multi-architecture CI smoke checks and isolated Dockge release candidate instructions.
- Public self-hosting documentation and CRC-Covlib acknowledgement.

Development benchmarks on ARM64 Docker: 98 km planner 4.553 s (30/30 options); 20 km coverage 121 ms; network-aware Site Assessment 272 ms (three-run median). These are fixture-specific, not production guarantees. Native Intel, concurrent HTTP, calibration-heavy and browser validation remain pending; Orange Pi hardware validation is deferred until available. Automatic terrain preparation and ITU map handling remain outstanding.
