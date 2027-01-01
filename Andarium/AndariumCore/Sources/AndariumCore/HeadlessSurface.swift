// SPDX-License-Identifier: GPL-2.0-or-later

import Foundation

/// The guest-side surface suppression of the headless form: the settings and
/// package commands sent over the guest shell after boot so Android's own
/// system surfaces stay out of the way — no launcher, no setup wizard, no
/// notification shade or heads-up banners, no volume panel. SystemUI itself
/// is never disabled: the framework expects it, and permission dialogs and
/// media controls ride on it. Only its surfaces are quieted.
///
/// Every command is idempotent and safe to send on each boot; a command that
/// fails (a package the image does not carry, a setting the release does not
/// know) is logged by the caller and never blocks the start. The list is the
/// auditable record of what the headless form changes in the guest's data.
public enum HeadlessSurface {
    /// One shell command and what it is for, for the log.
    public struct Command: Equatable, Sendable {
        public var shell: String
        public var purpose: String

        public init(shell: String, purpose: String) {
            self.shell = shell
            self.purpose = purpose
        }
    }

    /// The commands in the order they are sent. Settings first (they take
    /// effect without a restart), then the package disables.
    public static let commands: [Command] = [
        // The setup wizard never runs: provisioning is the host's, and an
        // unfinished setup is what the app-open path waits on.
        Command(
            shell: "settings --user current put secure user_setup_complete 1",
            purpose: "mark setup complete"),
        Command(
            shell: "settings put global device_provisioned 1",
            purpose: "mark the device provisioned"),
        // No heads-up notification banners over a film.
        Command(
            shell: "settings put global heads_up_notifications_enabled 0",
            purpose: "quiet heads-up notifications"),
        // The guest's media volume stays at full: the iPhone's volume keys
        // govern the output, and Android's own panel never shows. The index
        // is past every stream's maximum; Android clamps it.
        Command(
            shell: "media volume --stream 3 --set 25",
            purpose: "hold guest media volume at full"),
        Command(
            shell: "settings put system volume_music_speaker 25",
            purpose: "keep the stored media volume at full"),
        // The launcher and the setup wizard leave the surface. Disabling is
        // per-user and reversible from the shell; the packages stay in the
        // image. Home then resolves to whatever minimal HOME the guest
        // carries, and the host opens apps by component, never through it.
        Command(
            shell: "pm disable-user --user 0 com.android.launcher3",
            purpose: "disable the launcher"),
        Command(
            shell: "pm disable-user --user 0 org.lineageos.setupwizard",
            purpose: "disable the setup wizard"),
        Command(
            shell: "pm disable-user --user 0 com.google.android.setupwizard",
            purpose: "disable the stock setup wizard"),
        // Stock apps a film app never needs leave the surface too; the
        // packages stay in the image (removing them is an image change).
        // Trebuchet stays enabled as the HOME fallback: other guest paths
        // still resolve a home activity, and the host's app list covers it,
        // so it is never the landing screen. Enabling also undoes an
        // earlier build's disable on guests already provisioned.
        Command(shell: "pm enable --user 0 org.lineageos.trebuchet", purpose: "keep Trebuchet as HOME fallback"),
        Command(shell: "pm disable-user --user 0 com.android.deskclock", purpose: "disable clock"),
        Command(shell: "pm disable-user --user 0 com.android.calendar", purpose: "disable calendar"),
        Command(shell: "pm disable-user --user 0 com.android.contacts", purpose: "disable contacts"),
        Command(shell: "pm disable-user --user 0 com.android.dialer", purpose: "disable dialer"),
        Command(shell: "pm disable-user --user 0 com.android.messaging", purpose: "disable messaging"),
        Command(shell: "pm disable-user --user 0 com.android.gallery3d", purpose: "disable gallery"),
        Command(shell: "pm disable-user --user 0 org.lineageos.eleven", purpose: "disable music"),
        Command(shell: "pm disable-user --user 0 org.lineageos.jelly", purpose: "disable browser"),
        Command(shell: "pm disable-user --user 0 org.lineageos.aperture", purpose: "disable camera app"),
        Command(shell: "pm disable-user --user 0 com.android.camera2", purpose: "disable stock camera"),
        Command(shell: "pm disable-user --user 0 org.lineageos.recorder", purpose: "disable recorder"),
        Command(shell: "pm disable-user --user 0 com.android.calculator2", purpose: "disable calculator"),
        Command(shell: "pm disable-user --user 0 org.lineageos.etar", purpose: "disable Etar calendar"),
        // Disabling does not stop a wizard or launcher already in front
        // on the first boot; force-stop them so provisioning ends now.
        Command(
            shell: "am force-stop org.lineageos.setupwizard",
            purpose: "stop the setup wizard"),
        Command(
            shell: "am force-stop com.google.android.setupwizard",
            purpose: "stop the stock setup wizard"),
        Command(
            shell: "am force-stop com.android.launcher3",
            purpose: "stop the launcher"),
    ]

    /// Sends every command over `shell`, in order, and returns the purposes
    /// of the ones that failed. Nothing here throws: a guest that cannot be
    /// asked at all fails every command, and the start carries on.
    public static func apply(
        over shell: any GuestShell, limit: Duration = .seconds(15)
    ) async -> [String] {
        var failed: [String] = []
        for command in commands {
            do {
                let output = try await shell.run(command.shell, limit: limit)
                if let exitCode = output.exitCode, exitCode != 0 {
                    failed.append(command.purpose)
                }
            } catch {
                failed.append(command.purpose)
            }
        }
        return failed
    }
}
