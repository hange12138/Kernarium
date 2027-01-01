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
    /// Install asked for before Android was running: the picker opens as
    /// soon as it is, so the install button can always be shown.
    @State private var pendingInstall = false
    /// Delete swiped before Android was running, likewise.
    @State private var pendingUninstall: AndroidApp?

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
                        Button("安装 APK") { requestInstall() }
                    }
                } else {
                    List {
                        ForEach(model.androidApps.installed) { app in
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
                        .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                            Button("删除", role: .destructive) { requestUninstall(app) }
                        }
                        }
                    }
                    .listSectionSpacing(.compact)
                    .refreshable { await model.refreshAndroidApps(afterAChange: true) }
                }
            }
            .background(Color(.systemGroupedBackground))
            .navigationTitle("安卓应用")
            .toolbar {
                // Always shown: before Android runs it starts Android and
                // the picker follows, instead of the button being absent
                // exactly when the list is only the old cache.
                ToolbarItem(placement: .topBarTrailing) {
                    Button("安装 APK", systemImage: "plus") { requestInstall() }
                        .accessibilityIdentifier("direct-launch-install")
                }
            }
            .onChange(of: model.phase) { _, phase in
                guard case .running(.normal) = phase else { return }
                // Running: list what Android has now, not the cache.
                model.refreshHeadlessAppsIfRunning()
                if pendingInstall {
                    pendingInstall = false
                    importing = true
                }
                if let app = pendingUninstall {
                    pendingUninstall = nil
                    model.uninstallAndroidApp(app)
                }
            }
            .task {
                if model.guest == nil { model.headlessCreateAndStart() }
                else { model.headlessAutoStartIfNeeded() }
                model.refreshHeadlessAppsIfRunning()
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

    private func requestInstall() {
        if case .running(.normal) = model.phase {
            importing = true
        } else {
            pendingInstall = true
            startAndroidIfStopped()
        }
    }

    private func requestUninstall(_ app: AndroidApp) {
        if case .running(.normal) = model.phase {
            model.uninstallAndroidApp(app)
        } else {
            pendingUninstall = app
            startAndroidIfStopped()
        }
    }

    private func startAndroidIfStopped() {
        if model.guest == nil {
            model.headlessCreateAndStart()
        } else if case .home = model.phase {
            model.start(.normal)
        }
    }
}
