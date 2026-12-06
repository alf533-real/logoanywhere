/*
 * MZ Labs 桌面标志 —— 纯装饰透明 logo 部件
 * 无背景、无交互；普通模式下鼠标点击穿透到桌面，不触发任何程序。
 * 位置与大小由用户在编辑模式（右键桌面 → 进入编辑模式）中调整。
 */
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasmoid

PlasmoidItem {
    id: root

    readonly property string logoPath: Plasmoid.configuration.image
    readonly property real logoOpacity: Plasmoid.configuration.opacity
    // 配置为空时回退到部件包内自带的默认矢量标志，保证手动添加也能直接显示
    readonly property url defaultSource: Qt.resolvedUrl("../images/default-logo.svg")
    readonly property url effectiveSource: {
        if (!root.logoPath) {
            return defaultSource;
        }
        return root.logoPath.indexOf("://") === -1
                ? encodeURI("file://" + root.logoPath)
                : root.logoPath;
    }

    Plasmoid.backgroundHints: PlasmaCore.Types.NoBackground
    preferredRepresentation: fullRepresentation

    fullRepresentation: Item {
        Layout.minimumWidth: 16
        Layout.minimumHeight: 16
        Layout.preferredWidth: 320
        Layout.preferredHeight: 320

        Image {
            anchors.fill: parent
            source: root.effectiveSource
            fillMode: Image.PreserveAspectFit
            smooth: true
            mipmap: true
            asynchronous: true
            opacity: root.logoOpacity
        }
    }
}
