plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}
val realtimeQa = providers.gradleProperty("buttonpointRealtimeQa").orNull == "true"
val axonPointer = providers.gradleProperty("buttonpointAxonPointer").map { it.toBooleanStrict() }.orElse(false)
val publicSource = rootProject.file("../../.buttonpoint-public-source").isFile
// Optional production signing for the release APK. Values come only from the
// environment or from Gradle properties kept outside Git; nothing is stored in
// the repository. When none is set, release builds stay unsigned.
fun releaseSigningValue(environmentName: String, propertyName: String): String? =
    providers.environmentVariable(environmentName).orNull?.takeIf { it.isNotBlank() }
        ?: providers.gradleProperty(propertyName).orNull?.takeIf { it.isNotBlank() }
val releaseKeystorePath = releaseSigningValue("BUTTONPOINT_ANDROID_KEYSTORE", "buttonpointReleaseKeystore")
val releaseKeystorePassword = releaseSigningValue("BUTTONPOINT_ANDROID_KEYSTORE_PASSWORD", "buttonpointReleaseKeystorePassword")
val releaseKeyAlias = releaseSigningValue("BUTTONPOINT_ANDROID_KEY_ALIAS", "buttonpointReleaseKeyAlias")
val releaseKeyPassword = releaseSigningValue("BUTTONPOINT_ANDROID_KEY_PASSWORD", "buttonpointReleaseKeyPassword")
val releaseSigningValues = listOf(releaseKeystorePath, releaseKeystorePassword, releaseKeyAlias, releaseKeyPassword)
val releaseSigningConfigured = releaseSigningValues.all { it != null }
check(releaseSigningConfigured || releaseSigningValues.all { it == null }) {
    "Release signing is partly configured. Set all of BUTTONPOINT_ANDROID_KEYSTORE, " +
        "BUTTONPOINT_ANDROID_KEYSTORE_PASSWORD, BUTTONPOINT_ANDROID_KEY_ALIAS and " +
        "BUTTONPOINT_ANDROID_KEY_PASSWORD (or the matching buttonpointRelease* Gradle properties)."
}
val skinAssets = layout.buildDirectory.dir("generated/buttonPointSkinAssets")
val prepareSkinAssets by tasks.registering(Sync::class) {
    val registry = rootProject.file("../../apps/windows/rc003/src/motedeck/assets/skin-spec/registry-v1.json")
    val template = rootProject.file("../../skin-spec/bundled/ButtonPoint-Skin-Template-Android.zip")
    val windowsTemplate = rootProject.file("../../skin-spec/bundled/ButtonPoint-Skin-Template-Windows.zip")
    val eva08 = rootProject.file("../../skin-spec/examples/ButtonPoint-Skin-EVA-08-Android.clickpilotskin")
    val eva08Sharing = rootProject.file("../../skin-spec/examples/ButtonPoint-Skin-EVA-08-Dual.clickpilotskin")
    val sources = listOf(registry, template, windowsTemplate) + if (publicSource) emptyList() else listOf(eva08, eva08Sharing)
    from(sources) { into("skin-spec") }
    into(skinAssets)
    doFirst {
        check(sources.all { it.isFile }) { "Required ButtonPoint skin inputs are missing" }
    }
}

android {
    namespace = "com.clickpilot.mobile"
    compileSdk = 35
    defaultConfig {
        applicationId = "com.clickpilot.mobile"
        manifestPlaceholders["buttonPointLabel"] = "ButtonPoint Mobile"
        minSdk = 26
        targetSdk = 35
        buildConfigField("boolean", "AXON_POINTER_CANDIDATE", axonPointer.get().toString())
        buildConfigField("boolean", "AXON_STOP_QA", "false")
        buildConfigField("boolean", "PRIVATE_BUILTIN_SKINS", (!publicSource).toString())
        versionCode = 40
        versionName = "0.2.27-prototype"
    }
    signingConfigs {
        if (releaseSigningConfigured) {
            create("release") {
                storeFile = file(releaseKeystorePath!!)
                storePassword = releaseKeystorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
            }
        }
    }
    buildTypes {
        release {
            // Production package ID com.clickpilot.mobile, without debug suffixes.
            if (releaseSigningConfigured) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
        debug {
            buildConfigField("boolean", "AXON_STOP_QA", providers.gradleProperty("buttonpointAxonStopQa")
                .map { it.toBooleanStrict() }.orElse(false).get().toString())
            // Local and CI previews must not claim the production package ID.
            applicationIdSuffix = if (realtimeQa) ".realtimeqa76" else ".debug"
            versionNameSuffix = if (axonPointer.get()) "-axon-dev" else "-dev"
            manifestPlaceholders["buttonPointLabel"] = if (realtimeQa) "ButtonPoint Realtime QA" else "@string/debug_app_name"
        }
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    bundle.language.enableSplit = false
    testOptions.unitTests.isIncludeAndroidResources = true
    testOptions.unitTests.all {
        val fixtures = rootProject.file("../../skin-spec/fixtures")
        val dualEva08 = rootProject.file("../../skin-spec/examples/ButtonPoint-Skin-EVA-08-Dual.clickpilotskin")
        it.systemProperty("clickpilot.skin.fixtures", fixtures.absolutePath)
        it.inputs.files(fileTree(fixtures))
        if (!publicSource) {
            it.systemProperty("clickpilot.skin.dualEva08", dualEva08.absolutePath)
            it.inputs.file(dualEva08)
        }
    }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
    sourceSets["main"].assets.srcDir(rootProject.file("../../apps/windows/rc003/src/motedeck/mobile_controller/shared"))
    sourceSets["main"].assets.srcDir(skinAssets)
}
tasks.named("preBuild") { dependsOn(prepareSkinAssets) }

if (publicSource) {
    val verifyPublicDistribution by tasks.registering(Exec::class) {
        val publicRoot = rootProject.file("../..")
        val python = providers.environmentVariable("BUTTONPOINT_PYTHON")
            .orElse(providers.environmentVariable("CLICKPILOT_PYTHON"))
            .orElse(if (System.getProperty("os.name").startsWith("Windows")) "python.exe" else "python3")
        workingDir(publicRoot)
        commandLine(python.get(), publicRoot.resolve("tools/check_public_source.py").absolutePath)
    }
    tasks.matching { it.name.matches(Regex("(package|sign)(Debug|Release)(Bundle)?")) }.configureEach {
        dependsOn(verifyPublicDistribution)
    }
}

val lockedApplicationClasspaths = setOf(
    "debugCompileClasspath", "debugRuntimeClasspath",
    "debugUnitTestCompileClasspath", "debugUnitTestRuntimeClasspath",
    "releaseCompileClasspath", "releaseRuntimeClasspath",
)
configurations.configureEach {
    if (name in lockedApplicationClasspaths) {
        resolutionStrategy.activateDependencyLocking()
    }
}

dependencies {
    implementation(platform("androidx.compose:compose-bom:2025.04.01"))
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    debugImplementation("androidx.compose.ui:ui-tooling")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.14.1")
    testImplementation("androidx.compose.ui:ui-test-junit4")
}
