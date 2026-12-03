# Captain Broadcast S6 — franchise artwork V4

The 15 approved franchise stories now drive two generated WebP background
colourways each (primary/home and secondary/alternate), used in the innings
header and captain panel. They are abstract background motifs, not new official
crest files. Existing uploaded logos, portraits and custom headers are kept.

The catalogue replaces Qualified Team (QTF) with Hyderabad Lions (HYL).
Hastinapur Yodha remains HYD. An old explicit QTF preset maps to HYL for new
snapshots; a matching Hyderabad name resolves automatically, including the
apostrophe variant. No team database records, owners, squads or results are
changed by this code.

Challenge Data > team > Captain Broadcast branding:
- Automatic: match complete franchise name.
- Select a named preset to override the automatic match.
- Team colours only: opt out of bundled artwork.
- Upload a primary or secondary header to override that specific colourway.
- Live preview lets you choose either header; tournament preview also supports automatic clash handling.

Old catalogue defaults are upgraded to the new palette for the broadcast.
Other explicitly stored Challenge Data colours take precedence. Update those
fields separately if all scorecard modes should use the new colours.

V4 snapshots record the artwork revision. Existing snapshots without a revision
use the unchanged legacy catalogue and WebP files (including QTF) to preserve
historical match renders. The existing legacy clash table is retained for those
snapshots; new colourways use actual colour distance.

The official logo images are still managed through Challenge Data. The new
background motifs do not generate or replace final franchise crest artwork.
