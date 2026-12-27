import SwiftUI

/// "Mac backup" in the Drive window: what's backed up where, the last result,
/// live progress and the settings.
struct BackupSection: View {
    @ObservedObject var drive: DriveController
    @ObservedObject var backup: BackupController

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                SectionLabel(text: "Mac backup")
                Spacer()
                if backup.isConfigured, !backup.isRunning {
                    Button("Back up now") { backup.runNow() }
                        .buttonStyle(LinkButtonStyle())
                        .font(.lexend(12, .medium))
                }
            }
            VStack(alignment: .leading, spacing: 0) {
                if !backup.isConfigured {
                    intro
                    Rectangle().fill(Brand.border).frame(height: 1)
                }
                SourceList(backup: backup)
                Rectangle().fill(Brand.border).frame(height: 1)
                PathRow(symbol: "externaldrive", title: "To", value: destinationText,
                        action: "Choose…", enabled: !drive.status.shares.isEmpty,
                        help: drive.status.shares.isEmpty ? "Sign in to the Drive first" : nil) { backup.chooseDestination() }
                if backup.isConfigured {
                    Rectangle().fill(Brand.border).frame(height: 1)
                    BackupStatusRow(backup: backup).padding(.horizontal, 12).padding(.vertical, 10)
                    Rectangle().fill(Brand.border).frame(height: 1)
                    HStack(spacing: 10) {
                        Image(systemName: "clock.arrow.circlepath")
                            .font(.system(size: 12, weight: .medium)).foregroundStyle(Brand.muted).frame(width: 18)
                        VStack(alignment: .leading, spacing: 1) {
                            Text("Back up automatically").font(.lexend(12.5, .medium))
                            Text("Files deleted here leave the Drive after a week")
                                .font(.lexend(11)).foregroundStyle(Brand.muted)
                        }
                        Spacer(minLength: 8)
                        Menu {
                            ForEach(BackupController.frequencies, id: \.minutes) { option in
                                Button(option.label) { backup.setFrequency(minutes: option.minutes) }
                            }
                            Divider()
                            Button("Only when I click Back up now") { backup.setFrequency(minutes: nil) }
                        } label: {
                            Text(BackupController.frequencyLabel(backup.settings)).font(.lexend(12, .medium))
                        }
                        .menuStyle(.borderlessButton)
                        .fixedSize()
                        .accessibilityLabel("How often to back up")
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 10)
                }
            }
            .background(Brand.card)
            .overlay(Rectangle().strokeBorder(Brand.border))
        }
        .sheet(isPresented: $backup.choosingDestination) {
            DriveFolderPicker(drive: drive, backup: backup) { backup.choosingDestination = false }
        }
    }

    private var intro: some View {
        Text("Copies folders on this Mac into one folder on the Drive, every hour unless you change it. Only new and changed files upload, so it's quick after the first time.")
            .font(.lexend(12))
            .foregroundStyle(Brand.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(12)
    }

    private var destinationText: String? {
        guard let settings = backup.settings, !settings.shareID.isEmpty else { return nil }
        return settings.remotePath.isEmpty ? settings.shareName : settings.shareName + "/" + settings.remotePath
    }
}

/// The Mac folders, each with where it lands in the Drive folder and its own last result.
private struct SourceList: View {
    @ObservedObject var backup: BackupController

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                Image(systemName: "laptopcomputer")
                    .font(.system(size: 12, weight: .medium)).foregroundStyle(Brand.muted).frame(width: 18)
                VStack(alignment: .leading, spacing: 1) {
                    Text("From").font(.lexend(12.5, .medium))
                    Text(summary).font(.lexend(11)).foregroundStyle(Brand.muted)
                }
                Spacer(minLength: 8)
                Button(sources.isEmpty ? "Choose…" : "Add folders…") { backup.addSources() }
                    .buttonStyle(LinkButtonStyle())
                    .font(.lexend(12, .medium))
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            ForEach(sources) { source in
                SourceRow(backup: backup, source: source)
            }
        }
    }

    private var sources: [BackupController.Source] { backup.settings?.sources ?? [] }

    private var summary: String {
        switch sources.count {
        case 0: return "Not chosen"
        case 1: return "1 folder"
        default: return "\(sources.count) folders"
        }
    }
}

private struct SourceRow: View {
    @ObservedObject var backup: BackupController
    let source: BackupController.Source

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon)
                .font(.system(size: 10, weight: .semibold)).foregroundStyle(tint)
                .frame(width: 18).padding(.top, 2)
            VStack(alignment: .leading, spacing: 2) {
                Text(BackupController.display(source.path))
                    .font(.mono(11.5)).lineLimit(1).truncationMode(.middle)
                Text(detail)
                    .font(.lexend(11)).foregroundStyle(isError ? Brand.danger : Brand.muted)
                    .lineLimit(2).truncationMode(.middle)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 8)
            Button {
                backup.removeSource(source)
            } label: {
                Image(systemName: "xmark").font(.system(size: 10, weight: .semibold))
            }
            .buttonStyle(.plain)
            .foregroundStyle(Brand.muted)
            .help("Stop backing up this folder. What's already on the Drive stays there.")
            .accessibilityLabel("Remove \(BackupController.display(source.path))")
        }
        .padding(.leading, 12)
        .padding(.trailing, 14)
        .padding(.vertical, 7)
        .overlay(alignment: .top) { Rectangle().fill(Brand.border).frame(height: 1).padding(.leading, 40) }
    }

    private var outcome: BackupController.Outcome? { backup.sourceOutcomes[source.path] }
    private var isRunningThis: Bool { backup.isRunning && backup.current?.path == source.path }
    private var isError: Bool { !isRunningThis && (outcome?.error != nil || outcome?.incomplete == true) }

    private var icon: String {
        if isRunningThis { return "arrow.up" }
        guard outcome != nil else { return "circle" }
        return isError ? "exclamationmark.triangle" : "checkmark"
    }

    private var tint: Color {
        if isRunningThis || outcome == nil { return Brand.muted }
        return isError ? Brand.danger : Brand.accent
    }

    private var detail: String {
        let target = destination
        if isRunningThis { return "Backing up now · " + target }
        guard let outcome else { return target }
        if let error = outcome.error { return error }
        let when = Calendar.current.isDateInToday(outcome.finishedAt)
            ? Formatting.time(outcome.finishedAt)
            : outcome.finishedAt.formatted(date: .abbreviated, time: .shortened)
        return (outcome.incomplete ? "Partly backed up " : "Backed up ") + when + " · " + target
    }

    /// Where it lands inside the To folder.
    private var destination: String {
        source.folder.isEmpty ? "straight into the To folder" : "into " + source.folder
    }
}

private struct PathRow: View {
    let symbol: String
    let title: String
    let value: String?
    let action: String
    let enabled: Bool
    var help: String?
    let run: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: symbol)
                .font(.system(size: 12, weight: .medium)).foregroundStyle(Brand.muted).frame(width: 18)
            VStack(alignment: .leading, spacing: 1) {
                Text(title).font(.lexend(12.5, .medium))
                Text(value ?? "Not chosen")
                    .font(value == nil ? .lexend(11) : .mono(11))
                    .foregroundStyle(Brand.muted)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            Spacer(minLength: 8)
            Button(action, action: run)
                .buttonStyle(LinkButtonStyle())
                .font(.lexend(12, .medium))
                .disabled(!enabled)
                .help(help ?? "")
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
    }
}

/// Running: phase, progress bar and counts. Otherwise the last result.
struct BackupStatusRow: View {
    @ObservedObject var backup: BackupController

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Image(systemName: icon).font(.system(size: 11, weight: .semibold)).foregroundStyle(tint)
                Text(title).font(.lexend(12.5, .medium)).lineLimit(1)
                Spacer(minLength: 6)
                if backup.isRunning {
                    Button("Stop") { backup.cancel() }.buttonStyle(LinkButtonStyle()).font(.lexend(11.5, .medium))
                } else if let last = backup.lastOutcome, last.failed > 0, last.firstFailure != nil, BackupFailureLog.exists {
                    Button("Show failures") { NSWorkspace.shared.open(BackupFailureLog.url) }
                        .buttonStyle(LinkButtonStyle()).font(.lexend(11.5, .medium))
                }
            }
            if backup.isRunning {
                GeometryReader { proxy in
                    ZStack(alignment: .leading) {
                        Rectangle().fill(Brand.secondary)
                        Rectangle().fill(Brand.fill).frame(width: proxy.size.width * backup.progress.fraction)
                    }
                }
                .frame(height: 3)
            }
            if let detail {
                Text(detail)
                    .font(isError ? .lexend(11) : .mono(10.5))
                    .foregroundStyle(isError ? Brand.danger : Brand.muted)
                    .lineLimit(3)
                    .truncationMode(.middle)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private var isError: Bool {
        guard !backup.isRunning, let last = backup.lastOutcome else { return false }
        return last.error != nil || last.incomplete
    }

    private var icon: String {
        if backup.isRunning { return "arrow.up" }
        guard backup.lastOutcome != nil else { return "clock" }
        return isError ? "exclamationmark.triangle" : "checkmark"
    }

    private var tint: Color {
        if backup.isRunning || backup.lastOutcome == nil { return Brand.foreground }
        return isError ? Brand.danger : Brand.accent
    }

    private var title: String {
        if backup.isRunning {
            switch backup.phase {
            case .scanning?: return "Looking for changes" + inFolder + "…"
            case .checking?: return "Checking the Drive…"
            case .folders?: return "Creating folders" + inFolder + "…"
            case .deleting?: return "Tidying up…"
            default: return "Backing up" + inFolder + "…"
            }
        }
        guard let last = backup.lastOutcome else { return "Not backed up yet" }
        let when = Calendar.current.isDateInToday(last.finishedAt)
            ? Formatting.time(last.finishedAt)
            : last.finishedAt.formatted(date: .abbreviated, time: .shortened)
        if last.error != nil { return "Last try " + when }
        return (last.incomplete ? "Partly backed up " : "Backed up ") + when
    }

    /// " in Documents (2 of 3)" while a run with several folders goes through them.
    private var inFolder: String {
        guard let current = backup.current, let sources = backup.settings?.sources, sources.count > 1,
              let index = sources.firstIndex(of: current) else { return "" }
        let name = URL(fileURLWithPath: current.path).lastPathComponent
        return " in \(name) (\(index + 1) of \(sources.count))"
    }

    private var detail: String? {
        if backup.isRunning {
            let p = backup.progress
            if backup.phase == .folders, p.filesTotal > 0 {
                return "\(p.filesDone.formatted()) of \(p.filesTotal.formatted()) folders on the Drive"
            }
            if backup.phase == .checking, p.filesTotal > 0 {
                return "\(p.filesDone.formatted()) of \(p.filesTotal.formatted()) changed files compared"
            }
            guard backup.phase == .uploading, p.filesTotal > 0 else { return nil }
            return "\(p.filesDone)/\(p.filesTotal) files · \(Formatting.bytes(p.bytesDone)) of \(Formatting.bytes(p.bytesTotal))"
        }
        guard let last = backup.lastOutcome else { return nil }
        if let error = last.error { return error }
        let sent = last.bytes > 0 ? " (\(Formatting.bytes(last.bytes)))" : ""
        var parts = ["\(last.uploaded.formatted()) uploaded\(sent)", "\(last.unchanged.formatted()) unchanged"]
        if last.deleted > 0 { parts.append("\(last.deleted) removed") }
        if last.noRecycleBin {
            parts.append("this share has no Recycle bin, so files deleted here stay on the Drive")
        } else if last.pendingDelete > 0 {
            parts.append("\(last.pendingDelete) deleted here, removed after a week")
        }
        if let gone = last.vanished, gone > 0 { parts.append("\(gone.formatted()) deleted here during the backup") }
        if last.failed > 0 {
            parts.append("\(last.failed.formatted()) failed, retried next time" + (last.firstFailure.map { " (\($0))" } ?? ""))
        }
        if last.unreadable > 0 {
            let names = last.unreadableSample.joined(separator: ", ")
            parts.append("couldn't read \(last.unreadable.formatted()) (\(names)); allow Ugreen Drive in System Settings → Privacy & Security → Full Disk Access")
        }
        if last.conflicts > 0 { parts.append("\(last.conflicts) skipped (a folder is in the way)") }
        return parts.joined(separator: " · ")
    }
}

/// The menu-bar panel's one-line version.
struct BackupMenuRow: View {
    @ObservedObject var drive: DriveController
    @ObservedObject var backup: BackupController

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                SectionLabel(text: "Mac backup")
                Spacer()
                if backup.isConfigured, !backup.isRunning {
                    Button("Back up now") { backup.runNow() }
                        .buttonStyle(LinkButtonStyle())
                        .font(.lexend(12, .medium))
                } else if !backup.isConfigured {
                    Button("Set up…") { Windows.shared.showMain(drive) }
                        .buttonStyle(LinkButtonStyle())
                        .font(.lexend(12, .medium))
                }
            }
            if backup.isConfigured {
                BackupStatusRow(backup: backup)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 9)
                    .background(Brand.card)
                    .overlay(Rectangle().strokeBorder(Brand.border))
            }
        }
    }
}
