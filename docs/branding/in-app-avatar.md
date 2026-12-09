# In-app DJConnect avatar

The shared Pi `AppBanner` uses the exact transparent `DJConnectBrandMark.svg`
from DJConnect's Apple iPad banner. The source is
`Apps/Shared/Assets.xcassets/DJConnectBrandMark.imageset/DJConnectBrandMark.svg`
at `djconnect-music-dj/djconnect-app` commit
`00671dc9de9d2221a15f44201155bfede6df0d87`
(`DJConnectLaunchBanner` → `DJConnectGlassBrandIcon`). Source bytes are
unchanged from `ab98a0e4fa7227390fdd28851958a199e619f0cd`;
SHA-256 `79bf5a70c58c222e5ebea6fa25f929d1c12b2127ee8a3c47c7aa9f907bd8460e`.

DJConnect-owned artwork, copyright © 2026 Peter van Tol, distributed under the
repository MIT license. The Pi application icon, shell/portal brand assets,
wordmark and live persona, artwork, and provider marks are unchanged.

For Flow, retained contributions, and session confirmation, current iPhone/iPad
uses the transparent, mood-colored resting `DJPersonaMark` vector
(`DJPersonaAvatarView.swift`, blob `c324860f50ca96e0473498037bcf9bb022b97018`).
Pi already shares this geometry as `DJSessionMenuSymbol` for its persona
avatars; its wrapper no longer paints an opaque or dark disk behind it. A
keyboard focus outline and the existing action badge remain distinct from the
artwork. The static About brand mark and the live mood persona keep their
respective native roles.
