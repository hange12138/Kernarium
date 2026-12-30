// SPDX-License-Identifier: GPL-2.0-or-later

import AndariumCore
import SwiftUI

/// The headless form's opening screen: Android's installed apps, and nothing
/// else. A tap opens the app — starting Android first where it is stopped,
/// through the same request path an App Intent takes — so opening the
/// application lands in an Android app, never on a desktop. The full Home
/// stays one button away for setup and settings.
struct DirectLaunchView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        NavigationStack {
            Group {
                if model.guest == nil {
                    // No guest yet: setup lives on the full Home.
                    ContentUnavailableView {
                        Label("No Android yet", systemImage: "iphone.gen3")
                    } description: {
                        Text("Set Android up once, then opening goes straight to its apps.")
                    } actions: {
                        Button("Set up Android") { model.headlessDirectLaunch = false }
                    }
                } else if model.androidApps.installed.isEmpty {
                    ContentUnavailableView {
                        Label("No apps yet", systemImage: "square.grid.2x2")
                    } description: {
                        Text("Apps installed in Android appear here. Start Android to install the first one.")
                    } actions: {
                        Button("Start Android") { model.start(.normal) }
                    }
                } else {
                    List(model.androidApps.installed) { app in
                        Button {
                            model.requestAndroidApp(app.component, label: app.label)
                        } label: {
                            HStack(spacing: 12) {
                                AndroidAppIconView(app: app, size: 44)
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(verbatim: app.label)
                                        .foregroundStyle(Color.primary)
                                    Text(verbatim: app.component.packageName)
                                        .font(.footnote)
                                        .foregroundStyle(.secondary)
                                        .lineLimit(1)
                                        .truncationMode(.middle)
                                }
                                Spacer(minLength: 4)
                                Image(systemName: "chevron.forward")
                                    .font(.footnote.weight(.semibold))
                                    .foregroundStyle(Color(.tertiaryLabel))
                                    .accessibilityHidden(true)
                            }
                        }
                        .accessibilityIdentifier("direct-launch-\(app.id)")
                    }
                    .listSectionSpacing(.compact)
                }
            }
            .background(Color(.systemGroupedBackground))
            .navigationTitle("Android Apps")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Home", systemImage: "gearshape") {
                        model.headlessDirectLaunch = false
                    }
                    .accessibilityIdentifier("direct-launch-home")
                }
            }
            .task { model.headlessAutoStartIfNeeded() }
        }
    }
}
