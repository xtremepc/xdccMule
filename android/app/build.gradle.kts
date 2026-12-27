import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

// packaging/build_android.sh passes these; the defaults suit a build from the repo
val radice = rootDir.parentFile
val ruota: String? = providers.gradleProperty("xdccmuleRuota").orNull   // the project's wheel
val pythonBuild: String = providers.gradleProperty("xdccmulePython").orNull
    ?: File(radice, ".venv/bin/python").path
val fileFirma = File(providers.gradleProperty("xdccmuleFirma").orNull
    ?: (System.getProperty("user.home") + "/.xdccmule-android/firma.properties"))

android {
    namespace = "it.xdccmule"
    compileSdk = 36

    defaultConfig {
        applicationId = "it.xdccmule"
        minSdk = 29
        targetSdk = 36
        versionCode = 10701
        versionName = "1.7.1"
        ndk {
            // Python 3.13 in Chaquopy is 64-bit only; x86_64 is for the emulator
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    signingConfigs {
        if (fileFirma.isFile) {
            val p = Properties().apply { fileFirma.inputStream().use { load(it) } }
            create("firma") {
                storeFile = File(p.getProperty("storeFile"))
                storePassword = p.getProperty("storePassword")
                keyAlias = p.getProperty("keyAlias")
                keyPassword = p.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("firma")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}

chaquopy {
    defaultConfig {
        version = "3.13"
        buildPython(pythonBuild)
        pip {
            if (ruota != null) {
                install("$ruota[web,sshkeys]")
            } else {
                logger.warn("xdccMule: manca -PxdccmuleRuota (usa packaging/build_android.sh)")
            }
            // versions that have Android packages in the Chaquopy repository (cp313)
            install("cryptography==42.0.8")
            install("aiohttp==3.10.10")
            install("bcrypt==3.2.2")
            // the newest asyncssh that still accepts cryptography 42 (2.24 wants >= 48)
            install("asyncssh==2.23.1")
        }
        // aiohttp serves the page from real files: web/static and the icons must be on disk
        extractPackages("xdccmule", "certifi")
    }
}
