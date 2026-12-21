import SwiftUI

/// Picks the backup's Drive folder inside the app, from the Drive itself
/// (`ugd ls`). The macOS open panel reads the mounted volume and can hang the
/// app for a minute while the volume reconnects; this never touches it.
struct DriveFolderPicker: View {
    @ObservedObject var drive: DriveController
    @ObservedObject var backup: BackupController
    var close: () -> Void

    @State private var share: DriveStatus.Share?
    @State private var path = ""            // inside the share; "" = its top
    @State private var folders: [String] = []
    @State private var loading = false
    @State private var error: String?
    @State private var newName = ""
    @State private var naming = false
    /// Previews only: show this instead of loading from the Drive.
    var preset: (share: DriveStatus.Share, path: String, folders: [String])?

    private var shares: [DriveStatus.Share] {
        drive.status.shares.filter { $0.canWrite && !$0.locked }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Back up to").font(.lexend(15, .semibold))
                Text("Choose a folder on \(drive.driveName). Each Mac folder gets its own folder inside it.")
                    .font(.lexend(11.5)).foregroundStyle(Brand.muted)
            }
            .padding(16)
            Rectangle().fill(Brand.border).frame(height: 1)
            HStack(spacing: 0) {
                shareList.frame(width: 150)
                Rectangle().fill(Brand.border).frame(width: 1)
                folderList.frame(maxWidth: .infinity)
            }
            .frame(height: 300)
            Rectangle().fill(Brand.border).frame(height: 1)
            footer.padding(16)
        }
        .frame(width: 520)
        .background(Brand.background)
        .foregroundStyle(Brand.foreground)
        .onAppear(perform: start)
    }

    // MARK: Parts

    private var shareList: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 2) {
                ForEach(shares) { s in
                    row(icon: s.isPersonal ? "person" : "folder", title: s.name, selected: share?.id == s.id) {
                        open(s, "")
                    }
                }
                if shares.isEmpty {
                    Text("No shares you can save to").font(.lexend(11.5)).foregroundStyle(Brand.muted).padding(8)
                }
            }
            .padding(8)
        }
    }

    private var folderList: some View {
        VStack(alignment: .leading, spacing: 0) {
            breadcrumb.padding(.horizontal, 12).padding(.vertical, 8)
            Rectangle().fill(Brand.border).frame(height: 1)
            ScrollView {
                VStack(alignment: .leading, spacing: 2) {
                    if loading {
                        ProgressView().controlSize(.small).padding(12)
                    } else if let error {
                        Text(error).font(.lexend(11.5)).foregroundStyle(Brand.danger).padding(12)
                    } else if folders.isEmpty {
                        Text("No folders here. Back up here, or make a new folder.")
                            .font(.lexend(11.5)).foregroundStyle(Brand.muted).padding(12)
                    }
                    ForEach(folders, id: \.self) { name in
                        row(icon: "folder", title: name, selected: false, chevron: true) {
                            if let share { open(share, path.isEmpty ? name : path + "/" + name) }
                        }
                    }
                }
                .padding(8)
            }
        }
    }

    private var breadcrumb: some View {
        HStack(spacing: 4) {
            if let share {
                Button(share.name) { open(share, "") }.buttonStyle(LinkButtonStyle(tint: path.isEmpty ? Brand.foreground : Brand.muted))
                let parts = path.split(separator: "/").map(String.init)
                ForEach(parts.indices, id: \.self) { i in
                    Image(systemName: "chevron.right").font(.system(size: 9, weight: .semibold)).foregroundStyle(Brand.muted)
                    Button(parts[i]) { open(share, parts[...i].joined(separator: "/")) }
                        .buttonStyle(LinkButtonStyle(tint: i == parts.count - 1 ? Brand.foreground : Brand.muted))
                }
            }
            Spacer(minLength: 0)
        }
        .lineLimit(1)
    }

    private var footer: some View {
        HStack(spacing: 8) {
            if naming {
                TextField("Folder name", text: $newName)
                    .textFieldStyle(.roundedBorder).font(.lexend(12)).frame(width: 170)
                    .onSubmit(makeFolder)
                Button("Create", action: makeFolder).buttonStyle(LinkButtonStyle(tint: Brand.accent))
                    .disabled(newName.trimmingCharacters(in: .whitespaces).isEmpty)
            } else {
                Button("New Folder") { naming = true; newName = "" }
                    .buttonStyle(LinkButtonStyle(tint: Brand.accent))
                    .disabled(share == nil || loading)
            }
            Spacer()
            Button("Cancel", action: close).buttonStyle(SecondaryButtonStyle()).frame(width: 90)
                .keyboardShortcut(.cancelAction)
            Button("Back Up Here") {
                guard let share else { return }
                backup.setDestination(share: share, path: path)
                close()
            }
            .buttonStyle(PrimaryButtonStyle()).frame(width: 130)
            .disabled(share == nil)
            .keyboardShortcut(.defaultAction)
        }
    }

    private func row(icon: String, title: String, selected: Bool, chevron: Bool = false,
                     action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 8) {
                Image(systemName: icon).font(.system(size: 12)).foregroundStyle(Brand.muted).frame(width: 16)
                Text(title).font(.lexend(12.5)).lineLimit(1).truncationMode(.middle)
                Spacer(minLength: 4)
                if chevron {
                    Image(systemName: "chevron.right").font(.system(size: 9, weight: .semibold)).foregroundStyle(Brand.muted)
                }
            }
            .padding(.horizontal, 8).padding(.vertical, 6)
            .background(selected ? Brand.accentTint : Color.clear, in: RoundedRectangle(cornerRadius: Brand.radius))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    // MARK: Loading

    private func start() {
        if let preset {
            share = preset.share
            path = preset.path
            folders = preset.folders
            return
        }
        // Open where the backup goes now, else the first share.
        if let s = backup.settings, let current = shares.first(where: { $0.id == s.shareID }) {
            open(current, s.remotePath)
        } else if let first = shares.first {
            open(first, "")
        }
    }

    private func open(_ s: DriveStatus.Share, _ p: String) {
        share = s
        path = p
        naming = false
        load()
    }

    private func load() {
        guard let share else { return }
        let (id, p) = (share.id, path)
        loading = true
        error = nil
        Task {
            do {
                let data = try await drive.runCLI(["--share", id, "ls", p.isEmpty ? "/" : p])
                guard share.id == id, path == p else { return } // moved on meanwhile
                folders = Self.folderNames(fromListing: data)
            } catch {
                guard share.id == id, path == p else { return }
                folders = []
                self.error = error.localizedDescription
            }
            loading = false
        }
    }

    private func makeFolder() {
        let name = newName.trimmingCharacters(in: .whitespaces)
        guard let share, !name.isEmpty, !name.contains("/") else { return }
        let target = path.isEmpty ? name : path + "/" + name
        Task {
            do {
                _ = try await drive.runCLI(["--share", share.id, "mkdir", target])
                open(share, target)
            } catch {
                self.error = error.localizedDescription
            }
        }
    }

    /// Folder names from `ugd --json ls`, minus the Recycle bin and hidden ones.
    nonisolated static func folderNames(fromListing data: Data) -> [String] {
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let items = obj["items"] as? [[String: Any]] else { return [] }
        return items.compactMap { item -> String? in
            guard item["is_dir"] as? Bool == true, let name = item["name"] as? String,
                  !name.hasPrefix("."), !name.hasPrefix("#") else { return nil }
            return name
        }
        .sorted { $0.localizedStandardCompare($1) == .orderedAscending }
    }
}
