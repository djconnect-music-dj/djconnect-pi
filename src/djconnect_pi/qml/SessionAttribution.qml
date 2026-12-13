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
    property bool compactCredits: false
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
    readonly property Menu spotifyMenu: destinationLoader.item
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
            if (attribution.spotifyDestinations.length > 1) {
                if (attribution.spotifyMenu) attribution.spotifyMenu.open()
            } else Qt.openUrlExternally(attribution.spotifyURL)
        }

        Loader {
            id: destinationLoader
            active: attribution.spotifyDestinations.length > 1
            sourceComponent: Menu {
                id: destinations
                parent: spotifyLogo
                objectName: "sessionSpotifyDestinationMenu"
                margins: 8
                y: spotifyLogo.height
                Instantiator {
                    model: attribution.spotifyDestinations
                    onObjectAdded: (index, item) => destinations.insertItem(index, item)
                    onObjectRemoved: (index, item) => destinations.removeItem(item)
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
            readonly property Menu sourceMenu: menuLoader.item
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
            readonly property string creditLabel: displayLicense ? linkLabel + " · " + displayLicense : linkLabel
            function labelForLink(url) {
                const title = (modelData.link_titles || {})[url]
                if (title) return providerName && title !== providerName ? title + " · " + providerName : title
                return sourceUrls.length > 1 ? linkLabel + " · " + attribution.destinationLabel(url) : linkLabel
            }

            Layout.fillWidth: true
            spacing: 8

            SourceLink {
                id: compactCredit
                readonly property Menu destinationMenu: sourceRow.sourceMenu
                visible: attribution.compactCredits && sourceRow.sourceUrls.length > 0
                compact: true
                grouped: sourceRow.sourceUrls.length > 1
                text: sourceRow.creditLabel
                targetUrl: visible && !grouped ? sourceRow.sourceUrls[0] : ""
                width: Math.min(implicitWidth, sourceRow.width)
                onGroupRequested: if (destinationMenu) destinationMenu.open()
                onVisibleChanged: if (!visible && destinationMenu) destinationMenu.close()
            }
            Repeater {
                model: !attribution.compactCredits
                    && (attribution.individualSourceLinks || sourceRow.sourceUrls.length === 1)
                    ? sourceRow.sourceUrls : []
                SourceLink {
                    required property string modelData
                    text: sourceRow.labelForLink(modelData)
                    targetUrl: modelData
                    width: Math.min(implicitWidth, sourceRow.width)
                }
            }
            Loader {
                id: groupLoader
                active: !attribution.compactCredits && !attribution.individualSourceLinks && sourceRow.sourceUrls.length > 1
                visible: active
                width: Math.min(implicitWidth, sourceRow.width)
                sourceComponent: GlassButton {
                    objectName: "sessionAttributionSourceGroup"
                    text: sourceRow.linkLabel
                    iconName: "chevron_down"
                    tertiary: true
                    wrapText: true
                    onClicked: if (sourceRow.sourceMenu) sourceRow.sourceMenu.open()
                    onVisibleChanged: if (!visible && sourceRow.sourceMenu) sourceRow.sourceMenu.close()
                }
            }
            Loader {
                id: menuLoader
                active: sourceRow.sourceUrls.length > 1 && (attribution.compactCredits || !attribution.individualSourceLinks)
                visible: false
                sourceComponent: Menu {
                    id: destinationsMenu
                    objectName: "sessionAttributionSourceMenu"
                    margins: 8
                    parent: attribution.compactCredits ? compactCredit : groupLoader.item
                    y: parent ? parent.height : 0
                    width: Math.min(attribution.width, 420)
                    Instantiator {
                        model: sourceRow.sourceUrls.length > 1 ? sourceRow.sourceUrls : []
                        onObjectAdded: (index, item) => destinationsMenu.insertItem(index, item)
                        onObjectRemoved: (index, item) => destinationsMenu.removeItem(item)
                        MenuItem {
                            id: destination
                            required property string modelData
                            objectName: "sessionAttributionSourceDestination"
                            text: attribution.compactCredits
                                ? ((sourceRow.modelData.link_titles || {})[modelData] || attribution.destinationLabel(modelData))
                                : attribution.destinationLabel(modelData)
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
                visible: attribution.compactCredits && !sourceRow.sourceUrls.length
                    && !!(sourceRow.providerName || sourceRow.displayLicense)
                    && (!sourceRow.spotifyBrandCoversSource || !!sourceRow.displayLicense)
                text: [sourceRow.providerName, sourceRow.displayLicense].filter(value => !!value).join(" · ")
                width: Math.min(implicitWidth, sourceRow.width)
                textFormat: Text.PlainText
                color: BrandTheme.colors.text
                font.pixelSize: 16
                wrapMode: Text.Wrap
            }
            Text {
                visible: !attribution.compactCredits && !sourceRow.sourceUrls.length && text.length > 0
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
                visible: !attribution.compactCredits && !!sourceRow.displayLicense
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
        property bool compact: false
        property bool grouped: false
        signal groupRequested()
        objectName: grouped ? "sessionAttributionCompactGroup" : "sessionAttributionSourceLink"
        textFormat: Text.PlainText
        color: compact ? BrandTheme.colors.text : BrandTheme.colors.cyan
        font.pixelSize: 16
        font.underline: !compact || activeFocus
        wrapMode: Text.Wrap
        verticalAlignment: Text.AlignVCenter
        height: Math.max(implicitHeight, compact ? 28 : 44)
        activeFocusOnTab: visible && (grouped || targetUrl.length > 0)
        Accessible.role: grouped ? Accessible.Button : Accessible.Link
        Accessible.name: text
        Accessible.description: compact && !grouped ? targetUrl : ""
        Accessible.onPressAction: activate()
        Keys.onReturnPressed: activate()
        Keys.onSpacePressed: activate()
        TapHandler { onTapped: sourceLink.activate() }

        function activate() {
            if (!visible || !enabled) return
            if (grouped) groupRequested()
            else if (targetUrl.length) Qt.openUrlExternally(targetUrl)
        }
    }
}
