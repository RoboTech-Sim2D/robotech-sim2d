// -*-c++-*-
// Estado táctico en vivo generado por scripts/analizar_patrones_defensivos.py.
// Sin archivo o con estado vencido, el equipo conserva exactamente su lógica.

#ifndef LIVE_TACTICS_H
#define LIVE_TACTICS_H

class LiveTactics {
public:
    enum Mode { Balanced, Attack, Defense };
    enum Lane { LeftLane, CenterLane, RightLane };

    static LiveTactics & i();

    void update( int current_cycle );

    bool active() const { return M_active; }
    Mode mode() const { return M_mode; }
    Lane lane() const { return M_lane; }
    double confidence() const { return M_confidence; }
    double risk() const { return M_risk; }

private:
    LiveTactics() = default;

    bool M_active = false;
    int M_last_check = -1000;
    int M_decision_cycle = -1000;
    Mode M_mode = Balanced;
    Lane M_lane = CenterLane;
    double M_confidence = 0.0;
    double M_risk = 0.5;
};

#endif // LIVE_TACTICS_H
