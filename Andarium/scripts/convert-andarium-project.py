#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Emit a classic project.pbxproj for the Andarium application target.

Andarium ships its project as the JSON ``project.xcproj`` form, which Xcode 26
cannot open.  This converts the parts a device build needs -- the Andarium
application target, its synchronised source folders, resources (the guest
system image among them), embedded frameworks, script phases, the two local
Swift packages and the build settings -- into the older pbxproj format
(objectVersion 77), so the same tree builds on hosted images that still ship
Xcode 26 (the macos-26 workflow).  The JSON project stays the source of
truth: this script derives everything it can from it, runs in the CI
checkout before xcodebuild, and its output is never committed.

Derived from the converter in hhshhs0222/kernarium-device-build
(scripts/convert-andarium-project.py, GPL-2.0-or-later), adapted to the
current upstream project: the GuestHost/UI folder, the full localisation
catalogue set, the staged system image, per-configuration xcconfigs
(Debug/Release), the known regions, and every script phase of the target
(KosmicKrisp embedded as required, as the JSON project has it).

Run it from the repository root:

    python3 Andarium/scripts/convert-andarium-project.py

It writes ``Andarium/Andarium.xcodeproj/project.pbxproj`` and a shared
scheme, and moves the JSON project aside to ``Andarium/UpstreamProjectJSON/``
because Xcode scans the bundle for ``*.xcproj`` and would try to read it
instead of the conversion.  Test targets and the preview application stay
out: a device build carries no test bundles.
"""

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROJECT_DIR = os.path.join(ROOT, "Andarium")
SOURCE = os.path.join(PROJECT_DIR, "Andarium.xcodeproj", "project.xcproj")
DESTINATION = os.path.join(PROJECT_DIR, "Andarium.xcodeproj", "project.pbxproj")
SCHEME = os.path.join(PROJECT_DIR, "Andarium.xcodeproj", "xcshareddata",
                      "xcschemes", "Andarium.xcscheme")
# Where the JSON project goes: outside the bundle, because Xcode scans the
# bundle for "*.xcproj" and would try to read the backup instead.
BACKUP = os.path.join(PROJECT_DIR, "UpstreamProjectJSON", "project.xcproj")

TARGET = "Andarium"
PRODUCT_TYPE = "com.apple.product-type.application"
CONFIGURATIONS = ("Debug", "Release")
# Target settings whose value is a path relative to the project directory
# (Andarium/, where Info.plist, the entitlements and the bridging header
# live under Config/).  The conversion writes them with an explicit
# $(SRCROOT)/ prefix: a bare relative value is resolved against whatever
# directory the invoking build happens to use, and a build that misses the
# setting altogether falls back to Xcode's default
# $(TARGET_NAME)/Info.plist -- Andarium/Andarium/Info.plist, which does not
# exist.  The prefixed form names the real file unambiguously.
PATH_SETTINGS = ("INFOPLIST_FILE", "CODE_SIGN_ENTITLEMENTS",
                 "SWIFT_OBJC_BRIDGING_HEADER")
PATH_SETTING_TYPES = {
    "INFOPLIST_FILE": "text.plist.xml",
    "CODE_SIGN_ENTITLEMENTS": "text.plist.entitlements",
    "SWIFT_OBJC_BRIDGING_HEADER": "sourcecode.c.h",
}


def identifier(name):
    """A stable 24 character hexadecimal object identifier."""
    digest = 0x5EED
    for byte in name.encode():
        digest = (digest * 1099511628211 + byte) & 0xFFFFFFFFFFFFFFFF
    value = (digest ^ (digest >> 17)) & 0xFFFFFFFFFFFFFF
    return "%024X" % value


def read_project():
    if not os.path.exists(SOURCE) and not os.path.exists(BACKUP):
        return None
    text = open(SOURCE if os.path.exists(SOURCE) else BACKUP, encoding="utf-8").read()
    # The JSON form allows trailing commas; strict JSON does not.
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    return json.loads(text)


def expand_settings(settings):
    """Split ``KEY[config=Name]`` entries into the configurations."""
    base = {}
    per_config = {name: {} for name in CONFIGURATIONS}
    for key, value in settings.items():
        match = re.match(r"^(.*)\[config=([A-Za-z]+)\]$", key)
        if match:
            name, config = match.groups()
            if config in per_config:
                per_config[config][name] = value
            continue
        base[key] = value
    return base, per_config


def quote(value):
    if isinstance(value, list):
        return "(\n" + "".join('\t\t\t\t"%s",\n' % item for item in value) + "\t\t\t)"
    text = str(value)
    # An unquoted OpenStep plist token takes letters, digits and _ . / $ : @
    # only; anything with + - ( ) { } = , or a space has to be quoted.
    if re.fullmatch(r"[A-Za-z0-9_./$:@]+", text) and text:
        return text
    return '"%s"' % text.replace("\\", "\\\\").replace('"', '\\"')


def build_settings_block(settings, indent="\t\t\t\t"):
    lines = []
    for key in sorted(settings):
        value = settings[key]
        if isinstance(value, list):
            lines.append("%s%s = (" % (indent, quote(key)))
            for item in value:
                lines.append('%s\t"%s",' % (indent, item))
            lines.append("%s);" % indent)
        else:
            lines.append("%s%s = %s;" % (indent, quote(key), quote(value)))
    return "\n".join(lines)


def memberships(entry):
    """The target-membership names of a files entry, as plain strings."""
    names = []
    for item in entry.get("target-membership", []):
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict) and "build-phase" in item:
            names.append(item["build-phase"])
    return names


def collect(project):
    """What the Andarium target is made of, read from the JSON project."""
    source_folders = []
    resource_files = []      # (path, lastKnownFileType)
    embedded_frameworks = []  # xcframework names, copy phase with code sign

    def visit(entry, prefix):
        path = entry.get("path", "")
        full = os.path.normpath(os.path.join(prefix, path)) if path else prefix
        members = memberships(entry)
        if entry.get("kind") == "folder" and TARGET in members:
            source_folders.append(full)
            return
        if TARGET + "/resources" in members:
            if full.endswith(".xcstrings"):
                resource_files.append((full, "text.json.xcstrings"))
            elif full.endswith(".xcprivacy"):
                resource_files.append((full, "text.xml"))
            else:
                # A folder the application carries whole: the staged guest
                # system image (.build/andarium-system).
                resource_files.append((full, "folder"))
            return
        for item in entry.get("target-membership", []):
            if isinstance(item, dict) and item.get("build-phase", "").endswith("copy/Embed Frameworks"):
                name = os.path.basename(full)
                if name.endswith(".xcframework"):
                    embedded_frameworks.append(name[:-len(".xcframework")])
        for child in entry.get("children", []):
            visit(child, full if entry.get("kind") == "group" and path else prefix)

    for entry in project["files"]:
        visit(entry, "")
    return source_folders, resource_files, embedded_frameworks


def main():
    project = read_project()
    if project is None:
        if os.path.exists(DESTINATION):
            print("already converted:", DESTINATION)
            return 0
        raise SystemExit("no project source and no converted project")
    target = next(item for item in project["targets"] if item["name"] == TARGET)
    source_folders, resource_files, embedded_frameworks = collect(project)
    if not source_folders or not embedded_frameworks:
        raise SystemExit("conversion found no source folders or frameworks: "
                         "%r %r" % (source_folders, embedded_frameworks))
    config_files = {item["name"]: item["file"] for item in project["configurations"]}
    local_packages = []
    for package in project["packages"]:
        if package.get("kind") != "local":
            raise SystemExit("only local packages are converted: %r" % package)
        local_packages.append(package["path"])
    package_products = [item["product-name"]
                        for item in target.get("package-product-members", [])]

    # Every path the conversion writes must name a real file, checked here
    # so a wrong path fails the conversion step with its name, instead of
    # surfacing later as an xcodebuild "No such file or directory" against
    # a path nobody wrote.  The staged guest image and the packaged
    # frameworks live under ../.build and are made by earlier CI steps, so
    # they are the one exemption.
    def require(path, what):
        if ".build" in path.split("/"):
            return
        if not os.path.exists(os.path.normpath(os.path.join(PROJECT_DIR, path))):
            raise SystemExit("conversion %s does not exist: %s (under %s)"
                             % (what, path, PROJECT_DIR))

    for path in source_folders:
        require(path, "source folder")
    for path, _ in resource_files:
        require(path, "resource")
    for name in CONFIGURATIONS:
        require(config_files[name], "xcconfig")
    for path in local_packages:
        require(path, "local package")
    for key in PATH_SETTINGS:
        value = target["build-settings"].get(key)
        if value:
            require(value, key)

    objects = []
    ids = {}

    def ident(key):
        if key not in ids:
            ids[key] = identifier(key)
        return ids[key]

    # File references -----------------------------------------------------
    file_refs = {}

    def file_ref(key, path, file_type):
        object_id = ident("fileref:" + key)
        if object_id not in file_refs:
            body = ('\t\t%s /* %s */ = {isa = PBXFileReference; '
                    'lastKnownFileType = %s; path = "%s"; sourceTree = "<group>"; };'
                    % (object_id, os.path.basename(path), file_type, path))
            file_refs[object_id] = body
        return object_id

    # Xcode 26 adds the files below a synchronised folder by itself; a plain
    # folder reference in the sources phase compiles nothing any more.
    sync_groups = []
    for path in source_folders:
        object_id = ident("sync:" + path)
        sync_groups.append(object_id)
        objects.append(
            '\t\t%s /* %s */ = {\n\t\t\tisa = PBXFileSystemSynchronizedRootGroup;\n'
            '\t\t\tpath = "%s";\n\t\t\tsourceTree = "<group>";\n\t\t};'
            % (object_id, os.path.basename(path), path))
    resource_refs = [file_ref(path, path, file_type)
                     for path, file_type in resource_files]
    framework_refs = []
    for name in embedded_frameworks:
        path = "../.build/kernarium-xcframeworks/%s.xcframework" % name
        object_id = ident("fileref:xcf:" + name)
        file_refs[object_id] = (
            '\t\t%s /* %s.xcframework */ = {isa = PBXFileReference; '
            'lastKnownFileType = wrapper.xcframework; name = %s.xcframework; '
            'path = "%s"; sourceTree = "<group>"; };'
            % (object_id, name, name, path))
        framework_refs.append(object_id)

    xcconfig_refs = {}
    for name in CONFIGURATIONS:
        path = config_files[name]
        object_id = ident("fileref:xcconfig:" + path)
        xcconfig_refs[name] = object_id
        file_refs[object_id] = (
            '\t\t%s /* %s */ = {isa = PBXFileReference; '
            'lastKnownFileType = text.xcconfig; path = "%s"; '
            'sourceTree = "<group>"; };'
            % (object_id, os.path.basename(path), path))

    product_ref = ident("fileref:product")
    product_body = ('\t\t%s /* Andarium.app */ = {isa = PBXFileReference; '
                    'explicitFileType = wrapper.application; includeInIndex = 0; '
                    'path = Andarium.app; sourceTree = BUILT_PRODUCTS_DIR; };'
                    % product_ref)

    # Build files ---------------------------------------------------------
    build_files = []
    resource_build_ids = []
    for object_id in resource_refs:
        build_id = ident("build:res:" + object_id)
        build_files.append('\t\t%s /* in Resources */ = {isa = PBXBuildFile; '
                           'fileRef = %s; };' % (build_id, object_id))
        resource_build_ids.append(build_id)

    framework_build_ids = []
    for object_id in framework_refs:
        build_id = ident("build:fwk:" + object_id)
        build_files.append(
            '\t\t%s /* in Embed Frameworks */ = {isa = PBXBuildFile; fileRef = %s; '
            'settings = {ATTRIBUTES = (CodeSignOnCopy, RemoveHeadersOnCopy, ); }; };'
            % (build_id, object_id))
        framework_build_ids.append(build_id)

    # Local Swift packages ------------------------------------------------
    package_refs = []
    package_product_objects = []
    package_build_ids = []
    for path in local_packages:
        package_id = ident("package:" + path)
        package_refs.append(
            '\t\t%s /* XCLocalSwiftPackageReference "%s" */ = {\n'
            '\t\t\tisa = XCLocalSwiftPackageReference;\n'
            '\t\t\trelativePath = "%s";\n'
            '\t\t};' % (package_id, path, path))
    for product in package_products:
        # The product's package is the one whose manifest names it
        # (AndariumCore in AndariumCore, GuestHostCore in ../GuestHost/Core).
        owner = None
        for path in local_packages:
            manifest = os.path.join(PROJECT_DIR, path, "Package.swift")
            if os.path.exists(manifest) and re.search(
                    r'\.library\(\s*name:\s*"%s"' % re.escape(product),
                    open(manifest, encoding="utf-8").read()):
                owner = path
                break
        if owner is None:
            raise SystemExit("no local package owns product %s" % product)
        product_id = ident("package-product:" + product)
        package_product_objects.append(
            '\t\t%s /* %s */ = {\n'
            '\t\t\tisa = XCSwiftPackageProductDependency;\n'
            '\t\t\tpackage = %s /* XCLocalSwiftPackageReference "%s" */;\n'
            '\t\t\tproductName = %s;\n'
            '\t\t};' % (product_id, product, ident("package:" + owner), owner, product))
        build_id = ident("build:package:" + product)
        build_files.append(
            '\t\t%s /* %s in Frameworks */ = {isa = PBXBuildFile; '
            'productRef = %s /* %s */; };' % (build_id, product, product_id, product))
        package_build_ids.append(build_id)

    # Build phases, in the JSON project's order ---------------------------
    def phase(key, isa, name, files, extra=""):
        object_id = ident("phase:" + key)
        body = ['\t\t%s /* %s */ = {\n\t\t\tisa = %s;\n'
                '\t\t\tbuildActionMask = 2147483647;\n'
                '\t\t\tfiles = (' % (object_id, name, isa)]
        for item in files:
            body.append("\t\t\t\t%s," % item)
        body.append("\t\t\t);\n%s\t\t\trunOnlyForDeploymentPostprocessing = 0;\n\t\t};"
                    % extra)
        objects.append("\n".join(body))
        return object_id

    def script_phase(name, script):
        object_id = ident("phase:script:" + name)
        escaped = (script.replace("\\", "\\\\").replace('"', '\\"')
                   .replace("\n", "\\n"))
        objects.append(
            '\t\t%s /* %s */ = {\n'
            '\t\t\tisa = PBXShellScriptBuildPhase;\n'
            '\t\t\talwaysOutOfDate = 1;\n'
            '\t\t\tbuildActionMask = 2147483647;\n'
            '\t\t\tfiles = (\n\t\t\t);\n'
            '\t\t\tinputPaths = (\n\t\t\t);\n'
            '\t\t\tname = "%s";\n'
            '\t\t\toutputPaths = (\n\t\t\t);\n'
            '\t\t\trunOnlyForDeploymentPostprocessing = 0;\n'
            '\t\t\tshellPath = /bin/sh;\n'
            '\t\t\tshellScript = "%s";\n'
            '\t\t};' % (object_id, name, name, escaped))
        return object_id

    phase_ids = []
    for entry in target["build-phases"]:
        if entry == "compile-sources":
            phase_ids.append(phase("sources", "PBXSourcesBuildPhase",
                                   "Sources", []))
        elif entry == "frameworks":
            phase_ids.append(phase("frameworks", "PBXFrameworksBuildPhase",
                                   "Frameworks", package_build_ids))
        elif entry == "resources":
            phase_ids.append(phase("resources", "PBXResourcesBuildPhase",
                                   "Resources", resource_build_ids))
        elif isinstance(entry, dict) and entry.get("kind") == "copy":
            phase_ids.append(phase(
                "embed", "PBXCopyFilesBuildPhase", entry["name"],
                framework_build_ids,
                '\t\t\tdstPath = "";\n\t\t\tdstSubfolderSpec = 10;\n'))
        elif isinstance(entry, dict) and entry.get("kind") == "script":
            script = entry["script"]
            if isinstance(script, list):
                script = "\n".join(script)
            if not script.endswith("\n"):
                script += "\n"
            phase_ids.append(script_phase(entry["name"], script))
        else:
            raise SystemExit("unconverted build phase: %r" % (entry,))

    # Groups --------------------------------------------------------------
    def group(key, name, children, path=None):
        object_id = ident("group:" + key)
        lines = ['\t\t%s /* %s */ = {\n\t\t\tisa = PBXGroup;\n'
                 '\t\t\tchildren = (' % (object_id, name)]
        lines.extend("\t\t\t\t%s," % child for child in children)
        lines.append("\t\t\t);")
        if name and key != "main":
            lines.append("\t\t\tname = %s;" % quote(name))
        if path:
            lines.append('\t\t\tpath = "%s";' % path)
        lines.append('\t\t\tsourceTree = "<group>";\n\t\t};')
        objects.append("\n".join(lines))
        return object_id

    source_group = group("sources", "Andarium", [
        "%s /* %s */" % (ref, os.path.basename(path))
        for ref, path in zip(sync_groups, source_folders)])
    resource_group = group("resources", "Localization", [
        "%s /* %s */" % (ref, os.path.basename(path))
        for ref, (path, _) in zip(resource_refs, resource_files)])
    # The files PATH_SETTINGS name, as references of their own, so the
    # project carries the real Info.plist (Config/Info.plist) instead of
    # leaving Xcode to synthesise its default Andarium/Info.plist.
    path_setting_refs = []
    for key in PATH_SETTINGS:
        value = target["build-settings"].get(key)
        if value:
            path_setting_refs.append(
                "%s /* %s */" % (file_ref(value, value, PATH_SETTING_TYPES[key]),
                                  os.path.basename(value)))
    config_group = group("config", "Config", [
        "%s /* %s */" % (xcconfig_refs[name], os.path.basename(config_files[name]))
        for name in CONFIGURATIONS] + path_setting_refs)
    framework_group = group("frameworks", "Frameworks", [
        "%s /* %s.xcframework */" % (ref, name)
        for ref, name in zip(framework_refs, embedded_frameworks)])
    products_group = group("products", "Products",
                           ["%s /* Andarium.app */" % product_ref])
    main_group = group("main", "", [
        "%s /* Andarium */" % source_group,
        "%s /* Localization */" % resource_group,
        "%s /* Config */" % config_group,
        "%s /* Frameworks */" % framework_group,
        "%s /* Products */" % products_group,
    ])

    # Build configurations ------------------------------------------------
    project_base, project_configs = expand_settings(project["build-settings"])
    target_base, target_configs = expand_settings(target["build-settings"])

    def configuration(name, owner, settings, xcconfig_ref=None):
        object_id = ident("config:%s:%s" % (owner, name))
        lines = ['\t\t%s /* %s */ = {\n\t\t\tisa = XCBuildConfiguration;\n'
                 '\t\t\tbuildSettings = {' % (object_id, name)]
        lines.append(build_settings_block(settings))
        lines.append("\t\t\t};")
        if xcconfig_ref:
            lines.append("\t\t\tbaseConfigurationReference = %s /* %s */;"
                         % (xcconfig_ref, os.path.basename(config_files[name])))
        lines.append("\t\t\tname = %s;\n\t\t};" % name)
        objects.append("\n".join(lines))
        return object_id

    project_config_ids = []
    target_config_ids = []
    for name in CONFIGURATIONS:
        merged = dict(project_base)
        merged.update(project_configs.get(name, {}))
        merged.setdefault("IPHONEOS_DEPLOYMENT_TARGET", "26.0")
        project_config_ids.append(configuration(name, "project", merged))

        settings = dict(target_base)
        settings.update(target_configs.get(name, {}))
        settings.setdefault("IPHONEOS_DEPLOYMENT_TARGET", "26.0")
        for key in PATH_SETTINGS:
            value = settings.get(key)
            if value and not value.startswith(("/", "$")):
                settings[key] = "$(SRCROOT)/" + value
        target_config_ids.append(
            configuration(name, "target", settings, xcconfig_refs[name]))

    def config_list(key, owner, config_ids):
        object_id = ident("configlist:" + key)
        children = "\n".join("\t\t\t\t%s /* %s */," % (ref, name)
                             for ref, name in zip(config_ids, CONFIGURATIONS))
        objects.append(
            '\t\t%s /* Build configuration list for %s */ = {\n'
            '\t\t\tisa = XCConfigurationList;\n'
            '\t\t\tbuildConfigurations = (\n%s\n\t\t\t);\n'
            '\t\t\tdefaultConfigurationIsVisible = 0;\n'
            '\t\t\tdefaultConfigurationName = %s;\n'
            '\t\t};' % (object_id, owner, children,
                        project.get("default-configuration", "Release")))
        return object_id

    project_config_list = config_list("project", 'PBXProject "Andarium"',
                                      project_config_ids)
    target_config_list = config_list("target", 'PBXNativeTarget "Andarium"',
                                     target_config_ids)

    # Target and project --------------------------------------------------
    target_id = ident("target:" + TARGET)
    objects.append(
        '\t\t%s /* %s */ = {\n'
        '\t\t\tisa = PBXNativeTarget;\n'
        '\t\t\tbuildConfigurationList = %s /* Build configuration list for '
        'PBXNativeTarget "%s" */;\n'
        '\t\t\tbuildPhases = (\n%s\n\t\t\t);\n'
        '\t\t\tbuildRules = (\n\t\t\t);\n'
        '\t\t\tdependencies = (\n\t\t\t);\n'
        '\t\t\tfileSystemSynchronizedGroups = (\n%s\n\t\t\t);\n'
        '\t\t\tname = %s;\n'
        '\t\t\tpackageProductDependencies = (\n%s\n\t\t\t);\n'
        '\t\t\tproductName = %s;\n'
        '\t\t\tproductReference = %s /* Andarium.app */;\n'
        '\t\t\tproductType = "%s";\n'
        '\t\t};'
        % (target_id, TARGET, target_config_list, TARGET,
           "\n".join("\t\t\t\t%s," % item for item in phase_ids),
           "\n".join("\t\t\t\t%s /* %s */," % (ref, os.path.basename(path))
                     for ref, path in zip(sync_groups, source_folders)),
           TARGET,
           "\n".join("\t\t\t\t%s /* %s */," % (ident("package-product:" + product),
                                              product)
                     for product in package_products),
           TARGET, product_ref, PRODUCT_TYPE))

    regions = project.get("localizations", {}).get("supported", ["en", "Base"])
    project_id = ident("project")
    objects.append(
        '\t\t%s /* Project object */ = {\n'
        '\t\t\tisa = PBXProject;\n'
        '\t\t\tattributes = {\n'
        '\t\t\t\tBuildIndependentTargetsInParallel = 1;\n'
        '\t\t\t\tLastSwiftUpdateCheck = 2600;\n'
        '\t\t\t\tLastUpgradeCheck = 2600;\n'
        '\t\t\t\tpreferredProjectObjectVersion = 77;\n'
        '\t\t\t};\n'
        '\t\t\tbuildConfigurationList = %s /* Build configuration list for '
        'PBXProject "Andarium" */;\n'
        '\t\t\tdevelopmentRegion = %s;\n'
        '\t\t\thasScannedForEncodings = 0;\n'
        '\t\t\tknownRegions = (\n%s\n\t\t\t);\n'
        '\t\t\tmainGroup = %s;\n'
        '\t\t\tpackageReferences = (\n%s\n\t\t\t);\n'
        '\t\t\tproductRefGroup = %s /* Products */;\n'
        '\t\t\tprojectDirPath = "";\n'
        '\t\t\tprojectRoot = "";\n'
        '\t\t\ttargets = (\n\t\t\t\t%s /* %s */,\n\t\t\t);\n'
        '\t\t};'
        % (project_id, project_config_list,
           project.get("localizations", {}).get("development", "en"),
           "\n".join("\t\t\t\t%s," % quote(region) for region in regions),
           main_group,
           "\n".join('\t\t\t\t%s /* XCLocalSwiftPackageReference "%s" */,'
                     % (ident("package:" + path), path)
                     for path in local_packages),
           products_group, target_id, TARGET))

    header = ("// !$*UTF8*$!\n{\n\tarchiveVersion = 1;\n\tclasses = {\n\t};\n"
              "\tobjectVersion = 77;\n\tobjects = {\n\n")
    sections = "\n\n".join([
        "/* Begin PBXBuildFile section */\n" + "\n".join(build_files) +
        "\n/* End PBXBuildFile section */",
        "/* Begin PBXFileReference section */\n" +
        "\n".join(sorted(file_refs.values())) +
        "\n" + product_body + "\n/* End PBXFileReference section */",
        "/* Begin PBXGroup section */\n" + "\n".join(
            item for item in objects if "isa = PBXGroup" in item) +
        "\n/* End PBXGroup section */",
        "/* Begin PBXNativeTarget section */\n" + "\n".join(
            item for item in objects if "isa = PBXNativeTarget" in item) +
        "\n/* End PBXNativeTarget section */",
        "/* Begin PBXProject section */\n" + "\n".join(
            item for item in objects if "isa = PBXProject" in item) +
        "\n/* End PBXProject section */",
        "/* Begin PBXCopyFilesBuildPhase section */\n" + "\n".join(
            item for item in objects if "PBXCopyFilesBuildPhase" in item) +
        "\n/* End PBXCopyFilesBuildPhase section */",
        "/* Begin PBXFrameworksBuildPhase section */\n" + "\n".join(
            item for item in objects if "PBXFrameworksBuildPhase" in item) +
        "\n/* End PBXFrameworksBuildPhase section */",
        "/* Begin PBXResourcesBuildPhase section */\n" + "\n".join(
            item for item in objects if "PBXResourcesBuildPhase" in item) +
        "\n/* End PBXResourcesBuildPhase section */",
        "/* Begin PBXSourcesBuildPhase section */\n" + "\n".join(
            item for item in objects if "PBXSourcesBuildPhase" in item) +
        "\n/* End PBXSourcesBuildPhase section */",
        "/* Begin PBXFileSystemSynchronizedRootGroup section */\n" + "\n".join(
            item for item in objects if "PBXFileSystemSynchronizedRootGroup" in item) +
        "\n/* End PBXFileSystemSynchronizedRootGroup section */",
        "/* Begin PBXShellScriptBuildPhase section */\n" + "\n".join(
            item for item in objects if "PBXShellScriptBuildPhase" in item) +
        "\n/* End PBXShellScriptBuildPhase section */",
        "/* Begin XCBuildConfiguration section */\n" + "\n".join(
            item for item in objects if "isa = XCBuildConfiguration" in item) +
        "\n/* End XCBuildConfiguration section */",
        "/* Begin XCConfigurationList section */\n" + "\n".join(
            item for item in objects if "isa = XCConfigurationList" in item) +
        "\n/* End XCConfigurationList section */",
        "/* Begin XCLocalSwiftPackageReference section */\n" +
        "\n".join(package_refs) +
        "\n/* End XCLocalSwiftPackageReference section */",
        "/* Begin XCSwiftPackageProductDependency section */\n" +
        "\n".join(package_product_objects) +
        "\n/* End XCSwiftPackageProductDependency section */",
    ])
    footer = "\n\t};\n\trootObject = %s /* Project object */;\n}\n" % project_id

    with open(DESTINATION, "w", encoding="utf-8") as handle:
        handle.write(header + sections + footer)

    # Xcode refuses a project bundle without its workspace.
    workspace = os.path.join(PROJECT_DIR, "Andarium.xcodeproj",
                             "project.xcworkspace")
    os.makedirs(workspace, exist_ok=True)
    with open(os.path.join(workspace, "contents.xcworkspacedata"), "w",
              encoding="utf-8") as handle:
        handle.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                     '<Workspace\n   version = "1.0">\n'
                     '   <FileRef\n      location = "self:">\n'
                     '   </FileRef>\n</Workspace>\n')

    os.makedirs(os.path.dirname(SCHEME), exist_ok=True)
    with open(SCHEME, "w", encoding="utf-8") as handle:
        handle.write(SCHEME_TEMPLATE.replace("@ID@", target_id)
                     .replace("@NAME@", TARGET))

    # Xcode prefers the JSON project when both are present, so take it out
    # of the way; the conversion is now the only project the folder carries.
    if os.path.exists(BACKUP):
        if os.path.exists(SOURCE):
            os.remove(SOURCE)
    else:
        os.makedirs(os.path.dirname(BACKUP), exist_ok=True)
        os.replace(SOURCE, BACKUP)
    print("wrote", DESTINATION)
    print("wrote", SCHEME)
    print("source folders:", ", ".join(source_folders))
    print("resources:", ", ".join(path for path, _ in resource_files))
    print("embedded frameworks:", ", ".join(embedded_frameworks))
    return 0


SCHEME_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<Scheme LastUpgradeVersion = "2600" version = "1.7">
   <BuildAction parallelizeBuildables = "YES" buildImplicitDependencies = "YES">
      <BuildActionEntries>
         <BuildActionEntry buildForTesting = "YES" buildForRunning = "YES" buildForProfiling = "YES" buildForArchiving = "YES" buildForAnalyzing = "YES">
            <BuildableReference
               BuildableIdentifier = "primary"
               BlueprintIdentifier = "@ID@"
               BuildableName = "@NAME@.app"
               BlueprintName = "@NAME@"
               ReferencedContainer = "container:Andarium.xcodeproj">
            </BuildableReference>
         </BuildActionEntry>
      </BuildActionEntries>
   </BuildAction>
   <LaunchAction buildConfiguration = "Release" selectedDebuggerIdentifier = "Xcode.DebuggerFoundation.Debugger.LLDB" selectedLauncherIdentifier = "Xcode.DebuggerFoundation.Launcher.LLDB" launchStyle = "0" useCustomWorkingDirectory = "NO" ignoresPersistentStateOnLaunch = "NO" debugDocumentVersioning = "YES" debugServiceExtension = "internal" allowLocationSimulation = "YES">
      <BuildableProductRunnable runnableDebuggingMode = "0">
         <BuildableReference
            BuildableIdentifier = "primary"
            BlueprintIdentifier = "@ID@"
            BuildableName = "@NAME@.app"
            BlueprintName = "@NAME@"
            ReferencedContainer = "container:Andarium.xcodeproj">
         </BuildableReference>
      </BuildableProductRunnable>
   </LaunchAction>
   <ProfileAction buildConfiguration = "Release" shouldUseLaunchSchemeArgsEnv = "YES" savedToolIdentifier = "" useCustomWorkingDirectory = "NO" debugDocumentVersioning = "YES">
      <BuildableProductRunnable runnableDebuggingMode = "0">
         <BuildableReference
            BuildableIdentifier = "primary"
            BlueprintIdentifier = "@ID@"
            BuildableName = "@NAME@.app"
            BlueprintName = "@NAME@"
            ReferencedContainer = "container:Andarium.xcodeproj">
         </BuildableReference>
      </BuildableProductRunnable>
   </ProfileAction>
   <AnalyzeAction buildConfiguration = "Release"/>
   <ArchiveAction buildConfiguration = "Release" revealArchiveInOrganizer = "YES"/>
</Scheme>
"""

if __name__ == "__main__":
    sys.exit(main())
