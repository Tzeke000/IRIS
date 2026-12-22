plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// The screen is the desktop app's own React code (apps/ava-control, src/phone). Needs `npm ci` there once.
val ui by tasks.registering(Exec::class) {
    val desktop = rootProject.file("../ava-control")
    workingDir = desktop
    commandLine("npx", "vite", "build", "-c", "vite.phone.config.ts")
    inputs.dir(desktop.resolve("src"))
    inputs.files(desktop.resolve("phone.html"), desktop.resolve("vite.phone.config.ts"), desktop.resolve("package-lock.json"))
    outputs.dir(layout.buildDirectory.dir("ui"))
}

android {
    namespace = "iris.phone"
    compileSdk = 34
    defaultConfig {
        applicationId = "iris.phone"
        minSdk = 31          // setCommunicationDevice; her phone is 33
        targetSdk = 34
        versionCode = 1
        versionName = "1.0"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    sourceSets["main"].assets.srcDir(ui)
    sourceSets["main"].jniLibs.srcDir(layout.buildDirectory.dir("jniLibs"))    // echo/build.sh, once
    defaultConfig.ndk.abiFilters += listOf("arm64-v8a", "x86_64")
}

dependencies {
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("androidx.camera:camera-camera2:1.3.4")
    implementation("androidx.camera:camera-lifecycle:1.3.4")
    implementation("androidx.webkit:webkit:1.11.0")
    implementation("androidx.lifecycle:lifecycle-service:2.8.7")
}
