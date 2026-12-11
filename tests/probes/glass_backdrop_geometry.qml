import QtQuick
import "__MATERIAL__" as DJ
Item {
  width: __WIDTH__; height: 900
  Item { id: backdrop; width: 1024; height: 720; x: 25; y: 30 }
  Item { id: texture }
  Item {
    id: wrapper
    x: 110; y: 130
    DJ.GlassSurface { id: panel; x: 20; y: 26; width: 100; height: 80 }
  }
  function position(point, x, y) { return point.x === x && point.y === y }
  function expect(ok, reason) { if (!ok) throw Error(reason) }
  function verifyGeometry() {
    DJ.GlassStyle.enabled=true
    DJ.GlassStyle.hardware=true
    DJ.GlassStyle.backdrop=backdrop
    DJ.GlassStyle.texture=texture
    expect(panel.hardwareGlass && position(panel.backdropPosition,105,126), 'visible live panel')
    wrapper.x=120
    ++DJ.GlassStyle.geometryFrame
    expect(position(panel.backdropPosition,115,126), 'frame remaps visible material')
    panel.visible=false
    wrapper.x=180
    ++DJ.GlassStyle.geometryFrame
    expect(!panel.hardwareGlass && position(panel.backdropPosition,0,0), 'hidden panel has no mapping')
    panel.visible=true
    expect(panel.hardwareGlass && position(panel.backdropPosition,175,126), 're-entry maps latest location')
    panel.tertiary=true
    expect(!panel.hardwareGlass && position(panel.backdropPosition,0,0), 'tertiary uses fallback')
    panel.tertiary=false
    panel.primary=true
    expect(!panel.hardwareGlass && position(panel.backdropPosition,0,0), 'standard button uses fallback')
    panel.primary=false
    panel.hero=true
    expect(!panel.hardwareGlass && position(panel.backdropPosition,0,0), 'hero uses fallback')
    panel.hero=false
    panel.width=2049
    expect(!panel.hardwareGlass && position(panel.backdropPosition,0,0), 'oversize uses fallback')
    panel.width=100
    wrapper.x=1300
    ++DJ.GlassStyle.geometryFrame
    expect(!panel.hardwareGlass, 'outside backdrop')
    wrapper.x=120
    ++DJ.GlassStyle.geometryFrame
    expect(panel.hardwareGlass && position(panel.backdropPosition,115,126), 'onscreen again')
    DJ.GlassStyle.backdrop=null
    expect(!panel.hardwareGlass && position(panel.backdropPosition,0,0), 'disconnected backdrop closes material')
    return true
  }
  property bool result: false
  Component.onCompleted: result=verifyGeometry()
}
