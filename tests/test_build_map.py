import json
import os
from pathlib import Path
import tempfile
import unittest

from sdlc_team.build_map import plan_lines
from sdlc_team.orientation import Orientation
from sdlc_team.repository import Snapshot, git


SOURCE = "Common/Source/codec.cpp"
HEADER = "Common/Include/api.h"
PROPS = r"""<Project>
  <PropertyGroup><CommonRoot>$(MSBuildThisFileDirectory)Common\</CommonRoot></PropertyGroup>
  <ItemDefinitionGroup><ClCompile>
    <PreprocessorDefinitions>COMMON_API;%(PreprocessorDefinitions)</PreprocessorDefinitions>
    <AdditionalIncludeDirectories>$(CommonRoot)Include;%(AdditionalIncludeDirectories)</AdditionalIncludeDirectories>
  </ClCompile></ItemDefinitionGroup>
</Project>"""
PROJECT = r"""<Project xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup><ConfigurationType>DynamicLibrary</ConfigurationType></PropertyGroup>
  <ItemDefinitionGroup Condition="'$(Configuration)|$(Platform)'=='Release|x64'">
    <ClCompile><PreprocessorDefinitions>FEATURE_@=private_value;%(PreprocessorDefinitions)</PreprocessorDefinitions></ClCompile>
  </ItemDefinitionGroup>
  <ItemGroup><ClCompile Include="$(CommonRoot)Source\codec.cpp">
    <ExcludedFromBuild Condition="'$(Configuration)'=='Debug'">true</ExcludedFromBuild>
  </ClCompile></ItemGroup>
</Project>"""


class BuildMapTests(unittest.TestCase):
    def snapshot(self, files, **limits):
        tmp = tempfile.TemporaryDirectory(dir=os.getenv("SDLC_TEST_TMP"))
        self.addCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        git(repo, "init")
        for path, text in files.items():
            file = repo / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-m", "fixture")
        return Snapshot(repo, **limits)

    def test_matching_guards_and_property_sources_are_distinct_from_active_build_settings(self):
        snap = self.snapshot({"Directory.Build.props": PROPS, "A/A.vcxproj": PROJECT.replace("@", "A"),
                              "B/B.vcxproj": PROJECT.replace("@", "B"),
                              SOURCE: "// #ifdef IGNORE\n#if defined(FEATURE_A)\n#elif FEATURE_B\n#endif",
                              HEADER: "#ifndef COMMON_API\n#endif"})
        scan = Orientation(snap, [SOURCE, HEADER])
        details = scan.for_edits([SOURCE, HEADER], [])["build_map"]
        variants = details["source_variants"]
        self.assertEqual(variants[SOURCE]["guards"], ["FEATURE_A", "FEATURE_B"])
        self.assertEqual(variants[SOURCE]["projects_with_declaration"], {"FEATURE_A": 1, "FEATURE_B": 1})
        self.assertEqual(variants[SOURCE]["dll_count"], 2)
        self.assertEqual(variants[HEADER]["projects_with_declaration"], {"COMMON_API": 2})
        for item in variants[SOURCE]["projects"]:
            self.assertEqual(item["via"], "ClCompile")
            self.assertEqual(item["matching_definitions"][0]["condition"], "Release|x64")
            self.assertEqual(item["possible_exclusions"][0]["condition"], "Debug")
        for item in variants[HEADER]["projects"]:
            self.assertEqual(item["via"], "include_path")
            self.assertEqual(item["matching_definitions"][0]["from"], "Directory.Build.props")
        self.assertNotIn("private_value", json.dumps(details))
        self.assertIn("2 project matches", "\n".join(plan_lines(details)))

    def test_closest_props_and_explicit_imports_only(self):
        nested = '<Project><Import Project="../Directory.Build.props"/><Import Project="$(Unknown)/x.props"/></Project>'
        snap = self.snapshot({"Directory.Build.props": PROPS, "A/Directory.Build.props": "<Project/>",
                              "B/Directory.Build.props": nested, SOURCE: "#ifdef FEATURE_B\n#endif",
                              "A/A.vcxproj": PROJECT.replace("@", "A"), "B/B.vcxproj": PROJECT.replace("@", "B")})
        details = Orientation(snap, [SOURCE]).summary["build_map"]
        match, = details["source_variants"][SOURCE]["projects"]
        self.assertEqual(match["project"], "B/B.vcxproj")
        self.assertIn("unresolved import", match["unresolved"])
        self.assertGreater(details["unresolved_declarations"], 0)

    def test_projects_beyond_first_page_count_even_when_display_is_limited(self):
        files = {f"Modules/P{n:03}.vcxproj": PROJECT.replace("@", "A") for n in range(40)}
        files.update({"Directory.Build.props": PROPS, SOURCE: "#ifdef FEATURE_A\n#endif"})
        details = Orientation(self.snapshot(files), [SOURCE]).summary["build_map"]
        source = details["source_variants"][SOURCE]
        self.assertEqual(source["project_count"], 40)
        self.assertEqual(source["projects_with_declaration"]["FEATURE_A"], 40)
        self.assertLess(len(source["projects"]), 40)
        self.assertTrue(details["limited"])

    def test_invalid_optional_metadata_never_executes_or_masks_good_projects(self):
        files = {"big.vcxproj": "x" * 4001, "binary.csproj": "bad\0file",
                 "evil.vcxproj": '<!DOCTYPE x [<!ENTITY a SYSTEM "file:///not-read">]><Project>&a;</Project>',
                 "broken.csproj": "<Project>", "A.csproj": '<Project><ItemGroup><Compile Include="A.cs"/>'
                 '</ItemGroup></Project>', "A.cs": "", "tests/T.csproj": r'<Project><ItemGroup>'
                 r'<ProjectReference Include="..\A.csproj"/></ItemGroup></Project>'}
        details = Orientation(self.snapshot(files, max_file=4000), ["A.cs"]).summary["build_map"]
        self.assertEqual(set(details["skipped"]), {"big.vcxproj", "binary.csproj", "evil.vcxproj", "broken.csproj"})
        self.assertEqual([row["relation"] for row in details["targets"]], ["focus", "direct_consumer"])
        self.assertNotIn("file:///", json.dumps(details))

    def test_static_test_names_follow_proposed_files_without_changing_required_checks(self):
        files = {"CMakeLists.txt": """
            # add_library(fake lib.cpp)
            #[[ add_test(NAME hidden COMMAND tests) ]]
            add_library(core STATIC
                "lib.cpp")
            add_executable(tests test.cpp)
            target_link_libraries(tests PRIVATE core)
            add_test(NAME smoke COMMAND tests --private-argument)
            add_test(NAME edge COMMAND tests)
            add_test(NAME ${generated} COMMAND tests)
        """, "lib.cpp": "", "test.cpp": "", "other/CMakeLists.txt": """
            add_executable(unrelated other.cpp)
            target_link_libraries(unrelated PRIVATE core)
            add_test(NAME unrelated_test COMMAND unrelated)
        """}
        checks = [{"ctest": {"required": ["smoke"]}}]
        scan = Orientation(self.snapshot(files), [])
        details = scan.for_edits(["lib.cpp"], checks)["build_map"]
        self.assertEqual(details["outside_ctest_required"], ["edge"])
        self.assertEqual(details["unresolved_declarations"], 1)
        self.assertEqual(checks[0]["ctest"]["required"], ["smoke"])
        self.assertIn("may still run", "\n".join(plan_lines(details)))
        self.assertNotIn("--private-argument", json.dumps(details))
        self.assertNotIn("hidden", json.dumps(details))
