import QtQuick
import QtQuick.Window

// Decoration only: no hit handlers, implicit dimensions, or layout ownership.
Loader {
    id: root

    property string slotId: ""
    property var tokens: null
    property var skinTokens: tokens || (Window.window && Window.window.tokens ? Window.window.tokens : null)
    property real textureOpacity: 1
    property bool dark: !!skinTokens && skinTokens.darkMode
    readonly property var asset: skinTokens ? skinTokens.imageAssetForTheme(slotId, dark) : ({})
    readonly property url artworkSource: asset.source || ""
    readonly property var caps: asset.insets || [0, 0, 0, 0]
    readonly property var minimum: asset.minimum || [0, 0]
    readonly property bool fits: asset.mode !== "nine"
        || (width >= Math.max(minimum[0], caps[0] + caps[2])
            && height >= Math.max(minimum[1], caps[1] + caps[3]))
    readonly property bool hasTexture: item !== null && item.ready
    readonly property int skinRenderState: !visible || !artworkSource.toString().length ? 0
        : item && item.failed ? 2 : hasTexture ? 0 : 1
    onSkinRenderStateChanged: {
        if (skinRenderState === 2 && skinTokens && skinTokens.skinController
                && typeof skinTokens.skinController.visualError === "function")
            skinTokens.skinController.visualError(skinTokens.skinController.presentationEpoch, slotId)
    }

    anchors.fill: parent
    clip: asset.mode === "crop"
    visible: artworkSource.toString().length > 0 && fits
    active: visible
    opacity: textureOpacity * (asset.baseFallback ? 0.72 : 1)
    sourceComponent: active ? (asset.mode === "nine" ? slicedImage : simpleImage) : null

    Component {
        id: simpleImage

        Image {
            readonly property bool ready: status === Image.Ready
            readonly property bool failed: status === Image.Error
            source: root.artworkSource
            asynchronous: true
            smooth: true
            fillMode: root.asset.mode === "fit" ? Image.PreserveAspectFit
                : root.asset.mode === "crop" ? Image.PreserveAspectCrop : Image.Stretch
        }
    }

    Component {
        id: slicedImage

        Canvas {
            id: sliced
            readonly property url source: root.artworkSource
            readonly property bool ready: lastReady.length > 0 && lastReady === source.toString()
            // The controller can republish an identical asset map on unrelated
            // state changes. Only the geometry used by this Canvas invalidates it.
            readonly property string paintGeometry: [
                width, height, root.fits, root.caps.join(","),
                (root.asset.slice || []).join(","), (root.asset.size || []).join(",")
            ].join("/")
            property string loadedPath: ""
            property string lastReady: ""
            property bool failed: false

            function prepare() {
                const path = source.toString()
                if (path !== loadedPath) {
                    if (loadedPath.length > 0) unloadImage(loadedPath)
                    loadedPath = path
                    lastReady = ""
                    failed = false
                    if (path.length > 0) loadImage(path)
                }
                requestPaint()
            }

            onSourceChanged: prepare()
            Component.onCompleted: prepare()
            onImageLoaded: {
                failed = loadedPath.length > 0 && isImageError(loadedPath)
                requestPaint()
            }
            onPaintGeometryChanged: requestPaint()

            onPaint: {
                const ctx = getContext("2d")
                if (!ctx) return
                ctx.clearRect(0, 0, width, height)
                if (!loadedPath.length || !isImageLoaded(loadedPath) || !root.fits)
                    return

                const slice = root.asset.slice
                const sourceSize = root.asset.size
                if (!slice || !sourceSize)
                    return
                const sourceColumns = [0, slice[0], sourceSize[0] - slice[2], sourceSize[0]]
                const sourceRows = [0, slice[1], sourceSize[1] - slice[3], sourceSize[1]]
                const targetColumns = [0, root.caps[0], width - root.caps[2], width]
                const targetRows = [0, root.caps[1], height - root.caps[3], height]
                for (let row = 0; row < 3; ++row) {
                    for (let col = 0; col < 3; ++col) {
                        const sw = sourceColumns[col + 1] - sourceColumns[col]
                        const sh = sourceRows[row + 1] - sourceRows[row]
                        const dw = targetColumns[col + 1] - targetColumns[col]
                        const dh = targetRows[row + 1] - targetRows[row]
                        if (sw > 0 && sh > 0 && dw > 0 && dh > 0)
                            ctx.drawImage(loadedPath, sourceColumns[col], sourceRows[row], sw, sh,
                                          targetColumns[col], targetRows[row], dw, dh)
                    }
                }
                lastReady = loadedPath
            }
        }
    }
}
