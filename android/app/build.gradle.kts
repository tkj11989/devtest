plugins {
    id("com.android.application")
}

android {
    namespace = "com.numlex.app"
    compileSdk {
        version = release(37)
    }

    defaultConfig {
        applicationId = "com.numlex.app"
        minSdk = 24
        targetSdk = 37
        versionCode = 1
        versionName = "1.0.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation("androidx.webkit:webkit:1.15.0")
}

// The game itself is the web app at the repository root (index.html and its files). It is copied
// into the APK's assets on every build, so the web version stays the single source of truth.
abstract class CopyWebApp : DefaultTask() {
    @get:InputFiles abstract val webFiles: ConfigurableFileCollection
    @get:OutputDirectory abstract val outputDir: DirectoryProperty
    @get:Inject abstract val fs: FileSystemOperations

    @TaskAction
    fun copy() {
        fs.sync {
            from(webFiles)
            into(outputDir)
        }
    }
}

val copyWebApp = tasks.register<CopyWebApp>("copyWebApp") {
    val web = rootProject.layout.projectDirectory.dir("..")
    webFiles.from(
        web.file("index.html"), web.file("logo.svg"), web.file("icon-192.png"),
        web.file("icon-512.png"), web.file("manifest.webmanifest")
    )
}

androidComponents {
    onVariants { variant ->
        variant.sources.assets?.addGeneratedSourceDirectory(copyWebApp, CopyWebApp::outputDir)
    }
}
