import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "BrandTheme.js" as BrandTheme

ColumnLayout {
    id: attribution
    property var sources: []
    property var bulletinSources: []
    property bool privateBulletinHeadlines: false
    property bool requiresSpotify: false
    property string spotifyURL: ""
    property string sourceHeading: ""
    property bool individualSourceLinks: false
    readonly property bool ready: !requiresSpotify || (spotifyLogo.status === Image.Ready && spotifyURL.length > 0)
    readonly property Item spotifyFocusTarget: spotifyLogo
    readonly property var spotifyDestinations: {
        if (!requiresSpotify || !spotifyURL) return []
        const destinations = new Set([spotifyURL])
        for (const source of sources) {
            for (const link of source.links || []) {
                if (/^https:\/\/open\.spotify\.com(?::443)?(?:[/?#]|$)/i.test(link))
                    destinations.add(link)
            }
        }
        return Array.from(destinations)
    }
    property int spotifyDestinationsRevision: 0
    onSpotifyDestinationsChanged: {
        spotifyDestinationsRevision += 1
        if (spotifyMenu && spotifyMenu.opened) spotifyMenu.close()
    }
    spacing: 4

    function destinationLabel(url) {
        const address = url.split("#")[0]
        const queryTitle = address.match(/[?&]title=([^&]+)/)
        const path = address.split("?")[0].replace(/^https?:\/\/[^/]+/i, "").replace(/\/+$/, "")
        const segment = queryTitle ? queryTitle[1].replace(/\+/g, " ") : path.split("/").pop()
        if (!segment) return url
        let label = segment
        try { label = decodeURIComponent(segment) } catch (error) { }
        return label === "index.php" ? url : label.replace(/_/g, " ")
    }
    Image {
        id: spotifyLogo
        source: "spotify-attribution.png"
        visible: attribution.requiresSpotify && attribution.spotifyURL.length > 0
        Layout.preferredWidth: 90; Layout.preferredHeight: 44
        fillMode: Image.PreserveAspectFit
        Accessible.role: attribution.spotifyDestinations.length > 1 ? Accessible.Button : Accessible.Link
        Accessible.name: "Spotify"
        Accessible.onPressAction: activate()
        activeFocusOnTab: visible && attribution.ready
        Keys.onReturnPressed: function(event) { if (!event.isAutoRepeat) activate() }
        Keys.onSpacePressed: function(event) { if (!event.isAutoRepeat) activate() }
        TapHandler {
            property int pressedRevision: 0
            enabled: attribution.ready
            onPressedChanged: if (pressed) pressedRevision = attribution.spotifyDestinationsRevision
            onTapped: if (pressedRevision === attribution.spotifyDestinationsRevision) spotifyLogo.activate()
        }
        onVisibleChanged: if (!visible && spotifyMenu) spotifyMenu.close()
        Rectangle {
            anchors.fill: parent
            visible: spotifyLogo.activeFocus
            color: "transparent"
            radius: 6
            border.width: 2
            border.color: BrandTheme.colors.focus
        }

        function activate() {
            if (!visible || !attribution.ready) return
            if (attribution.spotifyDestinations.length > 1) spotifyMenu.open()
            else Qt.openUrlExternally(attribution.spotifyURL)
        }

        Menu {
            id: spotifyMenu
            objectName: "sessionSpotifyDestinationMenu"
            margins: 8
            y: spotifyLogo.height
            Instantiator {
                model: attribution.spotifyDestinations
                onObjectAdded: (index, item) => spotifyMenu.insertItem(index, item)
                onObjectRemoved: (index, item) => spotifyMenu.removeItem(item)
                MenuItem {
                    required property string modelData
                    objectName: "sessionSpotifyDestination"
                    text: attribution.destinationLabel(modelData)
                    Accessible.description: modelData
                    onTriggered: Qt.openUrlExternally(modelData)
                }
            }
        }
    }
    Repeater {
        model: attribution.bulletinSources
        Text {
            id: bulletinLink
            required property var modelData
            objectName: "sessionBulletinSourceLink"
            text: modelData.label; textFormat: Text.PlainText
            color: BrandTheme.colors.text; font.pixelSize: attribution.privateBulletinHeadlines ? 23 : 16
            font.underline: activeFocus || hover.hovered
            wrapMode: Text.WrapAnywhere; verticalAlignment: Text.AlignVCenter
            Layout.fillWidth: true; Layout.minimumHeight: 44
            activeFocusOnTab: true
            Accessible.role: Accessible.Link
            Accessible.name: modelData.accessible_label
            Accessible.description: modelData.url
            Accessible.onPressAction: activate()
            Keys.onReturnPressed: function(event) { if (!event.isAutoRepeat) activate() }
            Keys.onSpacePressed: function(event) { if (!event.isAutoRepeat) activate() }
            HoverHandler { id: hover }
            TapHandler { onTapped: bulletinLink.activate() }
            function activate() { if (visible && enabled) Qt.openUrlExternally(modelData.url) }
        }
    }
    Text {
        objectName: "sessionAttributionHeading"
        visible: text.length > 0 && attribution.ready && attribution.sources.some(row =>
            (row.links || []).some(url => !attribution.spotifyDestinations.includes(url)))
        text: attribution.sourceHeading
        textFormat: Text.PlainText
        color: BrandTheme.colors.muted
        font.pixelSize: 16
        font.bold: true
        Accessible.role: Accessible.Heading
    }
    Repeater {
        model: attribution.ready ? attribution.sources : []
        Flow {
            id: sourceRow
            required property var modelData
            readonly property string providerName: modelData.provider || ""
            readonly property var sourceUrls: (modelData.links || []).filter(url => !attribution.ready
                || !attribution.spotifyDestinations.includes(url))
            readonly property bool spotifyBrandCoversSource: attribution.requiresSpotify && attribution.ready
                && (modelData.links || []).some(url => attribution.spotifyDestinations.includes(url))
            readonly property string displayLicense: {
                const license = modelData.license || ""
                return license === "Spotify metadata display" || license === "public_page_short_reference" ? "" : license
            }
            readonly property string linkLabel: {
                if (providerName) return providerName
                djconnect.translationVersion
                return djconnect.t("session_attribution_source")
            }
            function labelForLink(url) {
                const title = (modelData.link_titles || {})[url]
                if (title) return providerName && title !== providerName ? title + " · " + providerName : title
                return sourceUrls.length > 1 ? linkLabel + " · " + attribution.destinationLabel(url) : linkLabel
            }

            Layout.fillWidth: true
            spacing: 8

            Repeater {
                model: attribution.individualSourceLinks || sourceRow.sourceUrls.length === 1
                    ? sourceRow.sourceUrls : []
                SourceLink {
                    required property string modelData
                    text: sourceRow.labelForLink(modelData)
                    targetUrl: modelData
                    width: Math.min(implicitWidth, sourceRow.width)
                }
            }
            GlassButton {
                id: sourceGroup
                objectName: "sessionAttributionSourceGroup"
                visible: !attribution.individualSourceLinks && sourceRow.sourceUrls.length > 1
                text: sourceRow.linkLabel
                iconName: "chevron_down"
                tertiary: true
                wrapText: true
                width: Math.min(implicitWidth, sourceRow.width)
                onClicked: sourceMenu.open()
                onVisibleChanged: if (!visible) sourceMenu.close()

                Menu {
                    id: sourceMenu
                    objectName: "sessionAttributionSourceMenu"
                    margins: 8
                    y: sourceGroup.height
                    width: Math.min(attribution.width, 420)
                    Instantiator {
                        model: sourceRow.sourceUrls
                        onObjectAdded: (index, item) => sourceMenu.insertItem(index, item)
                        onObjectRemoved: (index, item) => sourceMenu.removeItem(item)
                        MenuItem {
                            id: destination
                            required property string modelData
                            objectName: "sessionAttributionSourceDestination"
                            text: attribution.destinationLabel(modelData)
                            Accessible.description: modelData
                            contentItem: Text {
                                text: destination.text
                                textFormat: Text.PlainText
                                wrapMode: Text.WrapAnywhere
                                color: destination.palette.text
                            }
                            onTriggered: Qt.openUrlExternally(modelData)
                        }
                    }
                }
            }
            Text {
                visible: !sourceRow.sourceUrls.length && text.length > 0
                    && (!sourceRow.spotifyBrandCoversSource || !!sourceRow.displayLicense)
                text: sourceRow.providerName
                width: Math.min(implicitWidth, sourceRow.width)
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 16
                wrapMode: Text.Wrap
            }
            Text {
                objectName: "sessionSourceLicense"
                visible: !!sourceRow.displayLicense
                text: sourceRow.displayLicense ? (sourceRow.providerName || sourceRow.sourceUrls.length ? "· " : "")
                    + sourceRow.displayLicense : ""
                width: Math.min(implicitWidth, sourceRow.width)
                height: Math.max(implicitHeight, sourceRow.sourceUrls.length ? 44 : 0)
                verticalAlignment: Text.AlignVCenter
                textFormat: Text.PlainText
                color: BrandTheme.colors.muted
                font.pixelSize: 16
                wrapMode: Text.Wrap
            }
        }
    }

    component SourceLink: Text {
        id: sourceLink
        required property string targetUrl
        objectName: "sessionAttributionSourceLink"
        textFormat: Text.PlainText
        color: BrandTheme.colors.cyan
        font.pixelSize: 16
        font.underline: true
        wrapMode: Text.Wrap
        verticalAlignment: Text.AlignVCenter
        height: Math.max(implicitHeight, 44)
        activeFocusOnTab: visible && targetUrl.length > 0
        Accessible.role: Accessible.Link
        Accessible.name: text
        Accessible.onPressAction: activate()
        Keys.onReturnPressed: activate()
        Keys.onSpacePressed: activate()
        TapHandler { onTapped: sourceLink.activate() }

        function activate() {
            if (visible && targetUrl.length) Qt.openUrlExternally(targetUrl)
        }
    }
}
