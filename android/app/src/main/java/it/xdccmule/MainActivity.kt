package it.xdccmule

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.view.View
import android.view.WindowInsets
import android.webkit.CookieManager
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import android.window.OnBackInvokedDispatcher

/**
 * The whole interface is the web page served by the engine on 127.0.0.1, shown in a WebView
 * that carries the app key as its session cookie. The engine lives in MotoreService.
 */
class MainActivity : Activity(), MotoreService.Ascoltatore {

    private companion object {
        const val COOKIE = "xm_session"          // = xdccmule.web.auth.COOKIE
        const val HOST = "127.0.0.1"
        const val SCELTA_FILE = 7
        const val PERMESSI = 8
    }

    private lateinit var pagina: WebView
    private lateinit var stato: View
    private lateinit var attesa: ProgressBar
    private lateinit var titolo: TextView
    private lateinit var messaggio: TextView
    private lateinit var riprova: Button

    private var motore: MotoreService? = null
    private var collegata = false
    private var caricata: String? = null          // "porta/chiave" of the page in the WebView
    private var pulisciStoria = false
    private var sceltaFile: ValueCallback<Array<Uri>>? = null

    private val legame = object : ServiceConnection {
        override fun onServiceConnected(nome: ComponentName?, b: IBinder?) {
            val m = (b as MotoreService.Legame).servizio
            motore = m
            m.ascolta(this@MainActivity)
        }

        override fun onServiceDisconnected(nome: ComponentName?) {
            motore = null
        }
    }

    // ------------------------------------------------------------------ lifecycle
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        pagina = findViewById(R.id.pagina)
        stato = findViewById(R.id.stato)
        attesa = findViewById(R.id.attesa)
        titolo = findViewById(R.id.titolo)
        messaggio = findViewById(R.id.messaggio)
        riprova = findViewById(R.id.riprova)
        riprova.setOnClickListener {
            mostraAvvio()
            if (mancaPermessoFile()) {                        // Android 10: asked again
                requestPermissions(arrayOf(Manifest.permission.WRITE_EXTERNAL_STORAGE), PERMESSI)
                return@setOnClickListener
            }
            val m = motore
            if (m != null) m.riprova() else avviaServizio()   // not (yet) connected
        }
        bordi()
        preparaPagina()
        if (Build.VERSION.SDK_INT >= 33) {
            onBackInvokedDispatcher.registerOnBackInvokedCallback(
                OnBackInvokedDispatcher.PRIORITY_DEFAULT) { indietro() }
        }
        // Android 10 without the file permission: the engine starts once it is answered
        // (onRequestPermissionsResult), otherwise its first look at Download would fail
        if (!chiediPermessi()) avviaServizio()
    }

    /** Start the service and bind to it; on failure the error with Riprova, never a spinner. */
    private fun avviaServizio() {
        val intent = Intent(this, MotoreService::class.java)
        try {
            startForegroundService(intent)
        } catch (e: Exception) {          // IllegalState / ForegroundServiceStartNotAllowed
            mostraErrore(getString(R.string.errore_primo_piano))
            return
        }
        if (!collegata) collegata = bindService(intent, legame, BIND_AUTO_CREATE)
        if (!collegata) mostraErrore(getString(R.string.errore_collegamento))
    }

    override fun onDestroy() {
        motore?.smetti(this)
        motore = null
        if (collegata) {
            unbindService(legame)
            collegata = false
        }
        sceltaFile?.onReceiveValue(null)
        sceltaFile = null
        pagina.destroy()
        super.onDestroy()
    }

    /** Edge to edge (always from Android 15): the page avoids bars, cutout and keyboard. */
    private fun bordi() {
        if (Build.VERSION.SDK_INT < 30) return         // Android 10: adjustResize does it all
        if (Build.VERSION.SDK_INT < 35) {
            @Suppress("DEPRECATION")                    // from 15 it is always so
            window.setDecorFitsSystemWindows(false)
        }
        findViewById<View>(R.id.radice).setOnApplyWindowInsetsListener { v, ins ->
            val b = ins.getInsets(WindowInsets.Type.systemBars() or
                WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
            v.setPadding(b.left, b.top, b.right, b.bottom)
            WindowInsets.CONSUMED
        }
    }

    /** Android 10 only: from 11 the app writes its own files in Download without it. */
    private fun mancaPermessoFile(): Boolean = Build.VERSION.SDK_INT == 29 &&
        checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) !=
        PackageManager.PERMISSION_GRANTED

    /** Ask what is missing; true when the engine must wait for the answer (Android 10). */
    private fun chiediPermessi(): Boolean {
        val mancano = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= 33) mancano.add(Manifest.permission.POST_NOTIFICATIONS)
        if (Build.VERSION.SDK_INT == 29) mancano.add(Manifest.permission.WRITE_EXTERNAL_STORAGE)
        val daChiedere = mancano.filter {
            checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED
        }
        // without notifications the engine works all the same, just unseen: no waiting
        if (daChiedere.isNotEmpty()) requestPermissions(daChiedere.toTypedArray(), PERMESSI)
        return Manifest.permission.WRITE_EXTERNAL_STORAGE in daChiedere
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>,
                                            grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        // from 11 only notifications are asked, and the engine did not wait for them
        if (requestCode != PERMESSI || Build.VERSION.SDK_INT != 29) return
        // read again rather than the arrays: they are empty when the request was interrupted
        if (!mancaPermessoFile()) {
            mostraAvvio()
            val m = motore
            if (m != null) m.riprova() else avviaServizio()
        } else {
            mostraErrore(getString(R.string.errore_permesso_file))   // Riprova asks again
        }
    }

    // ------------------------------------------------------------------ page
    @SuppressLint("SetJavaScriptEnabled")
    private fun preparaPagina() {
        pagina.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            setSupportZoom(false)
        }
        pagina.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(v: WebView, r: WebResourceRequest): Boolean {
                if (r.url.host == HOST) return false
                apriFuori(r.url)                       // external links: the phone's browser
                return true
            }

            override fun onPageFinished(v: WebView, url: String?) {
                if (pulisciStoria) {
                    v.clearHistory()                   // Back never goes to an old address
                    pulisciStoria = false
                }
                if (caricata != null) {
                    stato.visibility = View.GONE
                    pagina.visibility = View.VISIBLE
                }
            }

            override fun onReceivedError(v: WebView, r: WebResourceRequest, e: WebResourceError) {
                if (r.isForMainFrame) {
                    caricata = null
                    mostraErrore(getString(R.string.errore_pagina, e.description))
                }
            }
        }
        pagina.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(v: WebView, cb: ValueCallback<Array<Uri>>,
                                           p: FileChooserParams): Boolean {
                sceltaFile?.onReceiveValue(null)
                sceltaFile = cb
                // ".db" is no MIME type: let the user pick any file, the page checks it
                val scegli = Intent(Intent.ACTION_GET_CONTENT)
                    .addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("*/*")
                return try {
                    startActivityForResult(scegli, SCELTA_FILE)
                    true
                } catch (e: ActivityNotFoundException) {
                    sceltaFile = null
                    false
                }
            }
        }
    }

    @Deprecated("Activity result of the file chooser")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == SCELTA_FILE) {
            sceltaFile?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(resultCode, data))
            sceltaFile = null
            return
        }
        @Suppress("DEPRECATION")
        super.onActivityResult(requestCode, resultCode, data)
    }

    private fun apriFuori(u: Uri) {
        try {
            startActivity(Intent(Intent.ACTION_VIEW, u))
        } catch (e: ActivityNotFoundException) {
            Toast.makeText(this, R.string.nessuna_app_link, Toast.LENGTH_SHORT).show()
        }
    }

    /** Back: the page closes its sheets and dialogs (history entries), else to background. */
    private fun indietro() {
        if (pagina.visibility == View.VISIBLE && pagina.canGoBack()) pagina.goBack()
        else moveTaskToBack(true)
    }

    @SuppressLint("GestureBackNavigation")          // only up to 12: from 13 the callback above
    @Deprecated("Android 12 and older; from 13 OnBackInvokedDispatcher")
    override fun onBackPressed() {
        indietro()
    }

    // ------------------------------------------------------------------ MotoreService
    override fun pronto(porta: Int, chiave: String) {
        val quale = "$porta/$chiave"
        if (quale == caricata) return
        caricata = quale
        mostraAvvio()
        val url = "http://$HOST:$porta/"
        val cookie = CookieManager.getInstance()
        cookie.setAcceptCookie(true)
        cookie.setCookie(url, "$COOKIE=$chiave; Path=/; SameSite=Strict") {
            cookie.flush()
            if (caricata == quale && !isDestroyed) {
                pulisciStoria = true
                pagina.loadUrl(url)
            }
        }
    }

    override fun errore(testo: String) {
        caricata = null
        mostraErrore(testo)
    }

    override fun chiudi() {
        // also when reopened during a long Esci: say why the app goes away
        Toast.makeText(this, R.string.chiusura_in_corso, Toast.LENGTH_LONG).show()
        finishAndRemoveTask()
    }

    private fun mostraAvvio() {
        pagina.visibility = View.INVISIBLE
        stato.visibility = View.VISIBLE
        attesa.visibility = View.VISIBLE
        titolo.setText(R.string.avvio)
        messaggio.visibility = View.GONE
        riprova.visibility = View.GONE
    }

    private fun mostraErrore(testo: String) {
        pagina.visibility = View.INVISIBLE
        stato.visibility = View.VISIBLE
        attesa.visibility = View.GONE
        titolo.setText(R.string.errore_titolo)
        messaggio.text = testo
        messaggio.visibility = View.VISIBLE
        riprova.visibility = View.VISIBLE
    }
}
