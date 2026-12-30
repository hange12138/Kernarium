// SPDX-License-Identifier: GPL-2.0-or-later

import Foundation

/// The address-space mode a guest runs in, after ALink's two tiers. The
/// fewer-addresses tier is the default on a free signing identity, which has
/// no Extended Virtual Addressing: the guest's RAM is held to the floor the
/// runtime already imposes there, the display renders below native scale and
/// the frame rate is capped, so a film app keeps its working set inside what
/// the process may hold. The standard tier lifts those caps where the host
/// can honour them. `auto` resolves from what the host offers; the choice
/// itself is the person's, kept beside the other display choices.
public enum AddressMode: String, CaseIterable, Codable, Sendable {
    case auto
    case fewerAddresses
    case standard

    /// The parameters one tier runs with. A cap of `nil` is no cap from the
    /// mode; the runtime's own bounds (`MemoryPolicy`) still apply.
    public struct Parameters: Equatable, Sendable {
        /// The most guest RAM the mode hands the runtime, in MiB.
        public var guestMemoryCapMiB: Int?
        /// The display's render scale as a fraction of the screen's native
        /// scale; 1 is native.
        public var renderScaleFraction: Double
        /// The frame rate the display is capped at, in Hz.
        public var maximumRefreshHz: Int
        /// How many Android apps stay resident: the foreground app plus this
        /// many recent ones.
        public var residentRecentApps: Int
        /// Whether the guest is pre-started when the host opens, before an
        /// app is chosen.
        public var preStartsGuest: Bool

        public init(
            guestMemoryCapMiB: Int?, renderScaleFraction: Double, maximumRefreshHz: Int,
            residentRecentApps: Int, preStartsGuest: Bool
        ) {
            self.guestMemoryCapMiB = guestMemoryCapMiB
            self.renderScaleFraction = renderScaleFraction
            self.maximumRefreshHz = maximumRefreshHz
            self.residentRecentApps = residentRecentApps
            self.preStartsGuest = preStartsGuest
        }
    }

    /// The fewer-addresses tier: the 1536 MiB floor, three-quarter render
    /// scale, 60 Hz, the foreground app and one recent app resident.
    public static let fewerAddressesParameters = Parameters(
        guestMemoryCapMiB: 1536, renderScaleFraction: 0.75, maximumRefreshHz: 60,
        residentRecentApps: 1, preStartsGuest: true)

    /// The standard tier: no mode cap on guest RAM (the runtime's bound
    /// decides), native render scale, 120 Hz where the screen offers it,
    /// three recent apps resident.
    public static let standardParameters = Parameters(
        guestMemoryCapMiB: nil, renderScaleFraction: 1, maximumRefreshHz: 120,
        residentRecentApps: 3, preStartsGuest: true)

    /// The tier `auto` resolves to: standard only where Extended Virtual
    /// Addressing gives the process the address space for it, the
    /// fewer-addresses tier everywhere else. A stated tier resolves to
    /// itself.
    public func resolved(hasExtendedVirtualAddressing: Bool) -> AddressMode {
        switch self {
        case .auto: hasExtendedVirtualAddressing ? .standard : .fewerAddresses
        case .fewerAddresses, .standard: self
        }
    }

    /// The parameters of the resolved tier.
    public func parameters(hasExtendedVirtualAddressing: Bool) -> Parameters {
        switch resolved(hasExtendedVirtualAddressing: hasExtendedVirtualAddressing) {
        case .standard: Self.standardParameters
        case .auto, .fewerAddresses: Self.fewerAddressesParameters
        }
    }

    /// The guest RAM a start hands the runtime under these parameters: the
    /// stored size held to the mode's cap, never below the least Android is
    /// offered (`Limits.minimumMemoryMiB`).
    public static func cappedGuestMemoryMiB(storedMiB: Int, parameters: Parameters) -> Int {
        guard let cap = parameters.guestMemoryCapMiB else { return storedMiB }
        return max(min(storedMiB, cap), Limits.minimumMemoryMiB)
    }
}
