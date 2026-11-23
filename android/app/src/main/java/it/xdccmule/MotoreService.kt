package it.xdccmule

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.drawable.Icon
import android.media.MediaScannerConnection
import android.net.wifi.WifiManager
import android.os.Binder
import android.os.Build
import android.os.Environment
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit

/**
 * Foreground service that keeps the Python engine (xdccmule.android.Servizio) running with
 * the screen off. Everything that touches its own fields runs on the main thread; Python
 * calls run on "xdccmule-python" (avvia/ferma) and "xdccmule-stato" (stato every 2 s).
 */
class MotoreService : Service() {

    /** The activity: told when the page can be opened, when start failed, when to close. */
    interface Ascoltatore {
        fun pronto(porta: Int, chiave: String)
        fun errore(testo: String)
        fun chiudi()
        /** Opened while a stop is still saving the queue: wait, the engine starts again. */
        fun inChiusura()
    }

    inner class Legame : Binder() {
        val servizio: MotoreService get() = this@MotoreService
    }

    /** Called by Python (engine thread) for every file completed on the phone. */
    class Avvisi(private val ctx: Context) {
        fun file(percorso: String) {
            MediaScannerConnection.scanFile(ctx, arrayOf(percorso), null, null)
        }
    }

    companion object {
        const val AZIONE_ESCI = "it.xdccmule.ESCI"
        private const val CANALE = "download"
        private const val NOTIFICA = 1
        private const val INTERVALLO_MS = 2_000L
        private const val ARRESTO_INATTIVO_MS = 60_000L
        private const val TENTATIVI_ARRESTO = 10          // Esci: up to 10 × ferma(60)
        private const val TAG = "xdccMule"
    }

    private val main = Handler(Looper.getMainLooper())
    private val python = Executors.newSingleThreadExecutor { Thread(it, "xdccmule-python") }
    private val orologio = Executors.newSingleThreadScheduledExecutor { Thread(it, "xdccmule-stato") }
    private var giro: ScheduledFuture<*>? = null

    @Volatile private var servizio: PyObject? = null      // xdccmule.android.Servizio
    @Volatile private var fermato = false                 // ferma() done: queue saved

    private val ascoltatori = mutableListOf<Ascoltatore>()
    private var porta: Int? = null
    private var chiave: String? = null
    private var errore: String? = null
    private var avviando = false
    private var chiusura = false
    private var finito = false                            // the stop of esci() is over
    private var distrutto = false                         // onDestroy ran: no more notifications
    private var inattivoDa = 0L
    private var testoNotifica = ""
    private var dettaglioNotifica: String? = null

    private val wakeLock: PowerManager.WakeLock by lazy {
        (getSystemService(POWER_SERVICE) as PowerManager)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "xdccMule:motore")
            .apply { setReferenceCounted(false) }
    }
    private val wifiLock: WifiManager.WifiLock by lazy {
        val modo = if (Build.VERSION.SDK_INT >= 34) WifiManager.WIFI_MODE_FULL_LOW_LATENCY
        else @Suppress("DEPRECATION") WifiManager.WIFI_MODE_FULL_HIGH_PERF
        (applicationContext.getSystemService(WIFI_SERVICE) as WifiManager)
            .createWifiLock(modo, "xdccMule:motore")
            .apply { setReferenceCounted(false) }
    }

    // ------------------------------------------------------------------ lifecycle
    override fun onCreate() {
        super.onCreate()
        val canale = NotificationChannel(CANALE, getString(R.string.canale_download),
            NotificationManager.IMPORTANCE_LOW)
        canale.description = getString(R.string.canale_descrizione)
        canale.setShowBadge(false)
        getSystemService(NotificationManager::class.java).createNotificationChannel(canale)
        testoNotifica = getString(R.string.notifica_avvio)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // every startForegroundService() wants its startForeground()
        if (!inPrimoPiano(notifica(testoNotifica))) {
            if (intent?.action == AZIONE_ESCI) esci()
            else if (!chiusura) mostraErrore(getString(R.string.errore_primo_piano))  // stops
            return START_NOT_STICKY
        }
        if (intent?.action == AZIONE_ESCI) {
            esci()
            return START_NOT_STICKY
        }
        if (chiusura && finito) {              // opened again after a finished Esci
            riparti()
            return START_STICKY
        }
        if (!chiusura && porta == null) {      // every start after an error is a new attempt
            errore = null
            avvia()
        }
        return START_STICKY            // killed by Android: restarted, the queue goes on
    }

    override fun onBind(intent: Intent?): IBinder = Legame()

    /** Swiped away from the recent apps: the app counts as closed (60 s countdown). */
    override fun onTaskRemoved(rootIntent: Intent?) {
        ascoltatori.clear()
        inattivoDa = 0L
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        distrutto = true
        giro?.cancel(false)
        orologio.shutdownNow()
        if (!fermato) {
            // Android is stopping us without Esci: save the queue. Queued after a start that
            // may still be running, so that engine is stopped too; waits at most 10 s here.
            python.execute { servizio?.let { ferma(it, 15) } }
        }
        python.shutdown()
        try {
            python.awaitTermination(10, TimeUnit.SECONDS)
        } catch (e: InterruptedException) {
            Thread.currentThread().interrupt()
        }
        rilasciaLock()
        // a stato() already running cannot be interrupted: its aggiorna is dropped above,
        // and whatever was posted before goes away with the notification
        main.removeCallbacksAndMessages(null)
        getSystemService(NotificationManager::class.java).cancel(NOTIFICA)
        super.onDestroy()
    }

    // ------------------------------------------------------------------ activity
    fun ascolta(a: Ascoltatore) {
        if (a !in ascoltatori) ascoltatori.add(a)
        inattivoDa = 0L
        val p = porta
        val k = chiave
        val e = errore
        when {
            chiusura && finito -> riparti()      // a start from scratch; pronto() follows
            chiusura -> a.inChiusura()
            p != null && k != null -> a.pronto(p, k)
            e != null -> a.errore(e)
        }
    }

    fun smetti(a: Ascoltatore) {
        ascoltatori.remove(a)
        inattivoDa = 0L
    }

    fun riprova() {
        if (chiusura || avviando) return
        val p = porta
        val k = chiave
        if (p != null && k != null) {          // the engine runs: only the page failed
            ascoltatori.toList().forEach { it.pronto(p, k) }
            return
        }
        errore = null
        // after an error the service stopped itself: started again (and in the foreground),
        // onStartCommand starts the engine
        try {
            startForegroundService(Intent(this, MotoreService::class.java))
        } catch (t: Exception) {             // e.g. ForegroundServiceStartNotAllowedException
            Log.e(TAG, "servizio non riavviabile", t)
            mostraErrore(getString(R.string.errore_primo_piano))
        }
    }

    // ------------------------------------------------------------------ engine
    private fun avvia() {
        if (avviando || chiusura) return
        avviando = true
        porta = null
        chiave = null
        aggiornaNotifica(getString(R.string.notifica_avvio))
        if (giro == null) {        // status, locks and the automatic stop, from now on
            giro = orologio.scheduleWithFixedDelay({ leggiStato() }, INTERVALLO_MS,
                INTERVALLO_MS, TimeUnit.MILLISECONDS)
        }
        val dati = File(filesDir, "dati").path
        val scaricati = File(Environment.getExternalStoragePublicDirectory(
            Environment.DIRECTORY_DOWNLOADS), "xdccMule").path
        python.execute {
            var p: Int? = null
            var k: String? = null
            var e: String?
            try {
                if (!Python.isStarted()) Python.start(AndroidPlatform(applicationContext))
                val s = servizio ?: Python.getInstance().getModule("xdccmule.android")
                    .callAttr("Servizio", dati, scaricati,
                        PyObject.fromJava(Avvisi(applicationContext))["file"])
                    .also { servizio = it }
                fermato = false
                val r = s.callAttr("avvia", 30)
                p = r.callAttr("get", "porta")?.toInt()
                k = r.callAttr("get", "chiave")?.toString()
                e = r.callAttr("get", "errore")?.toString()
            } catch (t: Throwable) {
                Log.e(TAG, "avvio del motore non riuscito", t)
                e = getString(R.string.errore_python, t.message ?: t.javaClass.simpleName)
            }
            main.post {
                avviando = false
                if (p != null && k != null) pronto(p, k)
                else mostraErrore(e ?: getString(R.string.errore_python, "?"))
            }
        }
    }

    private fun pronto(p: Int, k: String) {
        if (chiusura || distrutto) return
        porta = p
        chiave = k
        errore = null
        inattivoDa = 0L
        aggiornaNotifica(getString(R.string.notifica_attesa))
        ascoltatori.toList().forEach { it.pronto(p, k) }
    }

    /**
     * The engine is not running (start failed, it stopped by itself, no foreground allowed):
     * the page shows the error with Riprova and the service stops, so no notification is
     * left behind. While the activity is bound the service object lives on for Riprova.
     */
    private fun mostraErrore(testo: String) {
        if (chiusura || distrutto) return
        errore = testo
        porta = null
        chiave = null
        inattivoDa = 0L
        giro?.cancel(false)
        giro = null
        rilasciaLock()
        stopForeground(STOP_FOREGROUND_REMOVE)
        getSystemService(NotificationManager::class.java).cancel(NOTIFICA)
        testoNotifica = getString(R.string.notifica_avvio)
        dettaglioNotifica = null
        stopSelf()
        ascoltatori.toList().forEach { it.errore(testo) }
    }

    /** On "xdccmule-stato": read the engine, then decide on the main thread. */
    private fun leggiStato() {
        val s = servizio ?: return
        try {
            val st = s.callAttr("stato")
            val attivi = st.callAttr("get", "attivi")?.toInt() ?: 0
            val inCoda = st.callAttr("get", "in_coda")?.toInt() ?: 0
            val velocita = st.callAttr("get", "velocita")?.toString() ?: ""
            val err = st.callAttr("get", "errore")?.toString()
            main.post { aggiorna(attivi, inCoda, velocita, err) }
        } catch (t: Throwable) {
            Log.e(TAG, "lettura dello stato non riuscita", t)
            main.post { if (!chiusura) rilasciaLock() }   // the Wi-Fi lock has no timeout
        }
    }

    private fun aggiorna(attivi: Int, inCoda: Int, velocita: String, err: String?) {
        if (chiusura || avviando || distrutto) return
        if (err != null) {
            if (err != errore) mostraErrore(err)
        } else if (porta != null) {
            aggiornaNotifica(if (attivi > 0)
                getString(R.string.notifica_download, attivi, velocita)
            else getString(R.string.notifica_attesa))
        }
        val occupato = err == null && attivi + inCoda > 0
        if (occupato) prendiLock() else rilasciaLock()
        // closed app and nothing to do: stop after a minute
        if (ascoltatori.isEmpty() && !occupato) {
            val ora = SystemClock.elapsedRealtime()
            if (inattivoDa == 0L) inattivoDa = ora
            else if (ora - inattivoDa >= ARRESTO_INATTIVO_MS) esci()
        } else {
            inattivoDa = 0L
        }
    }

    /** Esci (notification) or nothing left to do: stop saving the queue, then go away. */
    private fun esci() {
        if (chiusura) return
        chiusura = true
        giro?.cancel(false)
        giro = null
        aggiornaNotifica(getString(R.string.notifica_chiusura))
        // the pages open now go away; one opened from here on waits and gets a new start
        val aperte = ascoltatori.toList()
        ascoltatori.clear()
        aperte.forEach { it.chiudi() }
        python.execute {
            // the foreground service stays until the engine has stopped (queue saved, a
            // copy to the network finished): Android would otherwise freeze it mid-save
            servizio?.let { s ->
                var giri = 0
                do {
                    wakeLock.acquire(90_000L)            // WakeLock is thread-safe
                    val finito = ferma(s, 60)
                    giri++
                } while (!finito && giri < TENTATIVI_ARRESTO)
            }
            main.post {
                Log.i(TAG, "Esci: fine (distrutto=$distrutto, pagine aperte=${ascoltatori.size})")
                if (!distrutto && ascoltatori.isNotEmpty()) {
                    riparti()                  // reopened during the stop: start again
                } else {
                    // a page that opens from now on (the service object may live on while
                    // Android destroys it) starts the engine again in ascolta/onStartCommand
                    finito = true
                    rilasciaLock()
                    stopForeground(STOP_FOREGROUND_REMOVE)
                    stopSelf()
                }
            }
        }
    }

    /** The stop is over (queue saved) but the app was opened meanwhile: a fresh start. */
    private fun riparti() {
        Log.i(TAG, "riaperta durante Esci: riparto")
        chiusura = false
        finito = false
        inattivoDa = 0L
        rilasciaLock()
        // the activity's startForegroundService made the service started again; the
        // foreground may already be gone (stopForeground after a finished stop)
        if (!inPrimoPiano(notifica(getString(R.string.notifica_avvio)))) {
            mostraErrore(getString(R.string.errore_primo_piano))
            return
        }
        avvia()
    }

    /** True when there is nothing more to wait for (stopped, or ferma itself failed). */
    private fun ferma(s: PyObject, secondi: Int): Boolean = try {
        fermato = s.callAttr("ferma", secondi)?.toBoolean() ?: true
        if (!fermato) Log.w(TAG, "il motore non si è ancora fermato dopo $secondi s")
        fermato
    } catch (t: Throwable) {
        Log.e(TAG, "arresto del motore non riuscito", t)
        true
    }

    // ------------------------------------------------------------------ locks
    private fun prendiLock() {
        // renewed at every status read: if this service ever got stuck, the lock would expire
        wakeLock.acquire(10 * 60_000L)
        if (!wifiLock.isHeld) wifiLock.acquire()
    }

    private fun rilasciaLock() {
        if (wakeLock.isHeld) wakeLock.release()
        if (wifiLock.isHeld) wifiLock.release()
    }

    // ------------------------------------------------------------------ notification
    private fun inPrimoPiano(n: Notification): Boolean = try {
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIFICA, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIFICA, n)
        }
        true
    } catch (t: Exception) {            // e.g. a sticky restart Android does not allow
        Log.e(TAG, "servizio in primo piano non permesso", t)
        false
    }

    private fun aggiornaNotifica(testo: String, dettaglio: String? = null) {
        if (distrutto) return                  // a late post must not bring it back
        if (testo == testoNotifica && dettaglio == dettaglioNotifica) return
        testoNotifica = testo
        dettaglioNotifica = dettaglio
        getSystemService(NotificationManager::class.java).notify(NOTIFICA, notifica(testo, dettaglio))
    }

    private fun notifica(testo: String, dettaglio: String? = dettaglioNotifica): Notification {
        val apri = PendingIntent.getActivity(this, 0,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val esci = PendingIntent.getService(this, 1,
            Intent(this, MotoreService::class.java).setAction(AZIONE_ESCI),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val b = Notification.Builder(this, CANALE)
            .setSmallIcon(R.drawable.ic_notifica)
            .setContentTitle(testo)
            .setContentIntent(apri)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setShowWhen(false)
            .setCategory(Notification.CATEGORY_SERVICE)
            .addAction(Notification.Action.Builder(
                Icon.createWithResource(this, R.drawable.ic_notifica),
                getString(R.string.esci), esci).build())
        if (dettaglio != null) {
            b.setContentText(dettaglio).setStyle(Notification.BigTextStyle().bigText(dettaglio))
        }
        if (Build.VERSION.SDK_INT >= 31) {
            b.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
        }
        return b.build()
    }
}
