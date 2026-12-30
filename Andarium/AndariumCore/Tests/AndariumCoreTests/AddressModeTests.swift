// SPDX-License-Identifier: GPL-2.0-or-later

import Foundation
import Testing

@testable import AndariumCore

/// The address-space modes: the fewer-addresses tier a free signing identity
/// runs, the standard tier Extended Virtual Addressing lifts it to, and the
/// guest RAM cap a start hands the runtime.
struct AddressModeTests {
    @Test func autoResolvesByExtendedVirtualAddressing() {
        #expect(AddressMode.auto.resolved(hasExtendedVirtualAddressing: false) == .fewerAddresses)
        #expect(AddressMode.auto.resolved(hasExtendedVirtualAddressing: true) == .standard)
        #expect(AddressMode.fewerAddresses.resolved(hasExtendedVirtualAddressing: true) == .fewerAddresses)
        #expect(AddressMode.standard.resolved(hasExtendedVirtualAddressing: false) == .standard)
    }

    @Test func fewerAddressesHoldsTheFloorScaleAndRate() {
        let parameters = AddressMode.auto.parameters(hasExtendedVirtualAddressing: false)
        #expect(parameters.guestMemoryCapMiB == 1536)
        #expect(parameters.renderScaleFraction == 0.75)
        #expect(parameters.maximumRefreshHz == 60)
        #expect(parameters.residentRecentApps == 1)
    }

    @Test func standardLiftsTheCaps() {
        let parameters = AddressMode.auto.parameters(hasExtendedVirtualAddressing: true)
        #expect(parameters.guestMemoryCapMiB == nil)
        #expect(parameters.renderScaleFraction == 1)
        #expect(parameters.maximumRefreshHz == 120)
    }

    @Test func theCapHoldsTheStoredSizeAndNeverGoesBelowTheFloor() {
        let fewer = AddressMode.fewerAddressesParameters
        #expect(AddressMode.cappedGuestMemoryMiB(storedMiB: 4096, parameters: fewer) == 1536)
        #expect(AddressMode.cappedGuestMemoryMiB(storedMiB: 1536, parameters: fewer) == 1536)
        #expect(AddressMode.cappedGuestMemoryMiB(storedMiB: 512, parameters: fewer) == Limits.minimumMemoryMiB)
        let standard = AddressMode.standardParameters
        #expect(AddressMode.cappedGuestMemoryMiB(storedMiB: 4096, parameters: standard) == 4096)
    }
}

/// The headless surface commands: every one is sent, a failure is named and
/// never stops the rest, and SystemUI is never among the disabled.
struct HeadlessSurfaceTests {
    private struct Shell: GuestShell {
        var failing: Set<String> = []
        func run(_ command: String, limit: Duration) async throws -> GuestShellOutput {
            if failing.contains(command) { throw CancellationError() }
            return GuestShellOutput(text: "", exitCode: 0)
        }
    }

    @Test func everyCommandIsSentAndFailuresAreNamed() async {
        let shell = Shell(failing: ["pm disable-user --user 0 com.android.launcher3"])
        let failed = await HeadlessSurface.apply(over: shell)
        #expect(failed == ["disable the launcher"])
    }

    @Test func systemUiIsNeverDisabled() {
        #expect(!HeadlessSurface.commands.contains { $0.shell.contains("com.android.systemui") })
    }
}
