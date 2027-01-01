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
    @State private var importing = false

    var body: some View {
        NavigationStack {
            Group {
                if model.guest == nil {
                    // No guest yet: setup lives on the full Home.
                    ContentUnavailableView {
                        Label("启动安卓", systemImage: "iphone.gen3")
                    } description: {
                        Text("正在准备安卓，完成后直接安装 APK。")
                    } actions: {
                        ProgressView()
                    }
                } else if model.androidApps.installed.isEmpty {
                    ContentUnavailableView {
                        Label("暂无应用", systemImage: "square.grid.2x2")
                    } description: {
                        Text("安装 APK 后，应用会出现在这里。")
                    } actions: {
                        if case .running = model.phase {
                            Button("安装 APK") { importing = true }
                        } else if case .home = model.phase {
                            Button("启动安卓") { model.start(.normal) }
                        } else {
                            ProgressView()
                        }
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
            .navigationTitle("安卓应用")
            .toolbar {
                if case .running = model.phase {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button("安装 APK", systemImage: "plus") { importing = true }
                            .accessibilityIdentifier("direct-launch-install")
                    }
                }
            }
            .task {
                if model.guest == nil { model.headlessCreateAndStart() }
                else { model.headlessAutoStartIfNeeded() }
            }
            .documentCopyPicker(isPresented: $importing, types: InstallRefusal.pickerTypes) { result in
                switch result {
                case .success(let picked):
                    guard let url = picked.urls.first else { return }
                    model.installPicked(url, staged: picked.folder)
                case .failure(let error):
                    model.documentPickerFailed(error, title: AppModel.installFailure)
                }
            }
        }
    }
}
