// SPDX-License-Identifier: GPL-2.0-or-later

import AVFoundation
import MediaPlayer
import UIKit

/// The iPhone's own output volume, stepped from the side keys in the
/// headless form: the guest's media volume stays at full
/// (`HeadlessSurface`), so what a person hears is governed here, by the
/// same output the hardware volume keys govern. iOS offers no direct
/// setter; the volume view's slider is the way applications step it, and
/// the view itself is never shown.
@MainActor
enum SystemVolume {
    /// One hardware-key step, as a fraction of full output.
    static let step: Float = 1.0 / 16.0

    private static var volumeView: MPVolumeView?

    /// Steps the system output volume up or down by one hardware-key step.
    static func step(up: Bool) {
        let current = AVAudioSession.sharedInstance().outputVolume
        set(min(max(current + (up ? step : -step), 0), 1))
    }

    private static func set(_ value: Float) {
        let view = volumeView ?? {
            let made = MPVolumeView(frame: CGRect(x: -100, y: -100, width: 1, height: 1))
            made.isHidden = true
            volumeView = made
            return made
        }()
        // The slider only takes the value while the view is in a window.
        if view.window == nil,
            let window = UIApplication.shared.connectedScenes
                .compactMap({ $0 as? UIWindowScene })
                .flatMap(\.windows)
                .first(where: \.isKeyWindow)
        {
            window.addSubview(view)
        }
        guard let slider = view.subviews.compactMap({ $0 as? UISlider }).first else { return }
        slider.value = value
        slider.sendActions(for: .valueChanged)
    }
}
